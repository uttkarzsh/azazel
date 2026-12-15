import asyncio
import json
import logging
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request

from azazel.config import get_settings
from azazel.gh.client import GitHubApp
from azazel.gh.webhook import parse_command, verify_signature
from azazel.jobs import Deps, run_task
from azazel.llm import make_llm
from azazel.store.db import Store

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    app.state.secret = s.github_webhook_secret.get_secret_value().encode()
    if not app.state.secret:  # anyone can sign with an empty key
        raise RuntimeError("AZAZEL_GITHUB_WEBHOOK_SECRET is not set")
    app.state.store = Store(s.db_path)
    app.state.deps = Deps(
        s, GitHubApp(s.github_app_id, s.github_private_key_path.read_text()), make_llm(s)
    )
    loop = asyncio.get_running_loop()
    for task_id in app.state.store.requeue_stuck():  # crash recovery
        loop.run_in_executor(None, run_task, task_id, app.state.deps)
    yield


app = FastAPI(lifespan=lifespan)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/webhook", status_code=202)
async def webhook(
    request: Request,
    background: BackgroundTasks,
    x_github_event: str = Header(),
    x_github_delivery: str = Header(),
    x_hub_signature_256: str | None = Header(default=None),
) -> dict[str, object]:
    body = await request.body()  # verify the RAW bytes, before any parsing
    if not verify_signature(request.app.state.secret, body, x_hub_signature_256):
        raise HTTPException(401, "bad signature")

    cmd = parse_command(x_github_event, json.loads(body))
    if cmd is None:
        return {"ignored": True}

    # Webhook handlers must answer fast (GitHub gives up after 10 s): store, schedule, return.
    task_id = request.app.state.store.create_task(
        repo=cmd.repo,
        issue_number=cmd.issue_number,
        installation_id=cmd.installation_id,
        sender=cmd.sender,
        mode=cmd.mode,
        title=cmd.title,
        body=cmd.body,
        question=cmd.question,
        dedupe_key=x_github_delivery,
    )
    if task_id is None:
        return {"duplicate": True}  # GitHub redelivered: already handled once
    # run_task is a sync function, so it runs in a thread after the response
    background.add_task(run_task, task_id, request.app.state.deps)
    return {"task_id": task_id}
