from dataclasses import dataclass

from azazel.config import Settings
from azazel.gh.client import GitHubApp, RepoClient
from azazel.llm import LLMClient
from azazel.store.db import Store


@dataclass
class Deps:
    settings: Settings
    app: GitHubApp
    llm: LLMClient


def run_task(task_id: str, deps: Deps) -> None:
    store = Store(deps.settings.db_path)
    if not store.claim(task_id, "queued", "running"):
        return
    task = store.get_task(task_id)
    gh = RepoClient(deps.app.installation_token(task["installation_id"]), task["repo"])
    gh.comment(
        task["issue_number"],
        f"Azazel got a `{task['mode']}` task (`{task_id[:8]}`). Placeholder for now.",
    )
    store.update_task(task_id, status="done")
