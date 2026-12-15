import base64
import contextlib
import logging
import os
import subprocess
import tempfile
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from sqlite3 import Row

from azazel.agent.loop import Agent, Message, RunResult
from azazel.agent.prompts import (
    followup_task,
    initial_messages,
    parse_labels,
    triage_task,
    trim_preamble,
)
from azazel.config import Settings
from azazel.gh.client import GitHubApp, RepoClient
from azazel.llm import LLMClient
from azazel.store.db import Store
from azazel.tools.fs import Workspace, fs_tools
from azazel.tools.git import git_tools
from azazel.tools.issues import issue_tools
from azazel.tools.registry import Registry
from azazel.trace import Tracer

log = logging.getLogger("azazel.jobs")
GITHUB = "https://github.com"
ALLOWED_ROLES = {"admin", "maintain", "write", "triage"}  # every run costs money: members only
MAX_COMMENT = 60_000  # GitHub's limit is 65536


@dataclass
class Deps:
    settings: Settings
    app: GitHubApp
    llm: LLMClient


def clone(repo: str, token: str, dest: Path) -> None:
    """Shallow clone. We only read the files; nothing from the repo is ever executed.

    The token goes in through the environment, so it never lands in .git/config or in `ps`.
    """
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",  # fail instead of waiting for a password
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": f"http.{GITHUB}/.extraheader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
        # no credential helpers: if our token is refused, git would erase the login saved on
        # this machine
        "GIT_CONFIG_KEY_1": "credential.helper",
        "GIT_CONFIG_VALUE_1": "",
    }
    # fixed command, no shell, and the repo name comes from a signed webhook
    p = subprocess.run(  # noqa: S603
        ["git", "clone", "--depth", "50", f"{GITHUB}/{repo}.git", str(dest)],  # noqa: S607
        capture_output=True,
        text=True,
        errors="replace",
        timeout=120,
        env=env,
    )
    if p.returncode != 0:
        raise RuntimeError(f"git clone failed: {p.stderr.strip()[:500]}")


def run_persisted(
    store: Store,
    task_id: str,
    messages: list[Message],
    registry: Registry,
    llm: LLMClient,
    s: Settings,
) -> RunResult:
    run_id = store.start_run(task_id, llm.model)
    for m in messages:
        store.append_message(run_id, m)
    tracer = Tracer(s.runs_dir / f"{run_id}.jsonl")
    agent = Agent(
        llm,
        registry,
        tracer,
        max_steps=s.max_steps,
        max_run_tokens=s.max_run_tokens,
        tool_output_chars=s.tool_output_chars,
        on_message=partial(store.append_message, run_id),
    )
    try:
        result = agent.run(messages)
    except Exception as e:
        store.finish_run(run_id, "error", error=repr(e))
        raise
    finally:
        tracer.close()
    store.finish_run(
        run_id,
        result.status,
        final=result.final,
        steps=result.steps,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
    )
    return result


def run_task(task_id: str, deps: Deps) -> None:
    store = Store(deps.settings.db_path)  # one connection per thread
    if not store.claim(task_id, "queued", "running"):  # duplicate or already handled
        return
    task = store.get_task(task_id)
    gh: RepoClient | None = None
    try:
        gh = RepoClient(deps.app.installation_token(task["installation_id"]), task["repo"])
        final = _handle(task, gh, store, deps)
        store.update_task(task_id, status="done", result=final)
    except Exception as e:
        log.exception("task %s failed", task_id)
        store.update_task(task_id, status="failed", result=repr(e))
        if gh is not None:
            with contextlib.suppress(Exception):
                gh.comment(
                    task["issue_number"],
                    "Azazel hit an error. A maintainer can retry with `/azazel`.",
                )


def _handle(task: Row, gh: RepoClient, store: Store, deps: Deps) -> str:
    n: int = task["issue_number"]
    if gh.permission(task["sender"]) not in ALLOWED_ROLES:
        gh.comment(n, "Only repository members with triage access or higher can call Azazel.")
        return "not authorized"

    with tempfile.TemporaryDirectory() as tmp:
        repo_dir = Path(tmp) / "clone"
        clone(task["repo"], gh.token, repo_dir)
        registry = Registry(
            [*fs_tools(Workspace(repo_dir)), *git_tools(repo_dir), *issue_tools(gh, n)]
        )
        if task["mode"] == "triage":
            prompt = triage_task(task["title"], task["body"], n)
        else:
            thread = [(c["user"]["login"], c["body"] or "") for c in gh.issue_comments(n)][-20:]
            prompt = followup_task(task["title"], task["body"], thread, task["question"])
        result = run_persisted(
            store, task["id"], initial_messages(prompt), registry, deps.llm, deps.settings
        )

    if result.status != "done":
        gh.comment(
            n, f"Azazel stopped early ({result.status}). A maintainer can retry with `/azazel`."
        )
        return result.final
    if task["mode"] == "triage":
        comment, labels = parse_labels(result.final)
        gh.comment(n, f"### Azazel triage\n\n{trim_preamble(comment)[:MAX_COMMENT]}")
        if labels:
            gh.add_labels(n, labels)
    else:
        gh.comment(n, result.final[:MAX_COMMENT])
    return result.final
