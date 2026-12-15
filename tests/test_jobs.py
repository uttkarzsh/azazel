import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from azazel import jobs
from azazel.config import Settings
from azazel.jobs import Deps, clone, run_task
from azazel.llm import LLMResponse, ToolCall
from azazel.store.db import Store

TRIAGE = "Now I have enough.\n\n**Summary**: 4 gives IIII.\n\nLABELS: bug, wontfix"


class FakeGitHub:
    """Stands in for RepoClient and records what would have been written to GitHub."""

    token = "tok"

    def __init__(self):
        self.role, self.comments, self.labels = "admin", [], []
        self.issues = [{"number": 6, "state": "open", "title": "9 is wrong", "body": "VIIII"}]

    def permission(self, user):
        return self.role

    def comment(self, issue, body):
        self.comments.append((issue, body))

    def add_labels(self, issue, labels):
        self.labels.append((issue, labels))

    def search_issues(self, query):
        return self.issues

    def issue_comments(self, number):
        return [{"user": {"login": "ann"}, "body": "still broken"}]


class FakeApp:
    def installation_token(self, installation_id):
        return "tok"


class ScriptedLLM:
    model = "scripted"

    def __init__(self):
        self.script, self.seen = [], []

    def chat(self, messages, tools):
        self.seen.append([dict(m) for m in messages])
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def asks(name, **args):
    return LLMResponse(None, [ToolCall("c1", name, json.dumps(args))], 10, 5)


def answers(text):
    return LLMResponse(text, [], 10, 5)


@pytest.fixture
def gh(monkeypatch):
    fake = FakeGitHub()
    monkeypatch.setattr(jobs, "RepoClient", lambda token, repo: fake)
    return fake


@pytest.fixture
def llm():
    return ScriptedLLM()


@pytest.fixture
def github_dir(tmp_path, monkeypatch):
    """A local folder that plays github.com, holding me/repo.git."""
    root = tmp_path / "github"
    repo = root / "me" / "repo.git"
    repo.mkdir(parents=True)
    (repo / "roman.py").write_text("PAIRS = []\n")
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    for args in (["init"], ["add", "."], ["commit", "-m", "start"]):
        subprocess.run(["git", "-C", str(repo), *identity, *args], check=True, capture_output=True)
    monkeypatch.setattr(jobs, "GITHUB", root.as_uri())
    return root


@pytest.fixture
def run(tmp_path, gh, llm, github_dir):
    settings = Settings(
        _env_file=None, db_path=tmp_path / "t.db", runs_dir=tmp_path / "runs", max_steps=3
    )
    store = Store(settings.db_path)

    def go(mode="triage", question=""):
        task_id = store.create_task(
            repo="me/repo",
            issue_number=1,
            installation_id=9,
            sender="me",
            mode=mode,
            title="Roman",
            body="4 gives IIII",
            question=question,
        )
        run_task(task_id, Deps(settings, FakeApp(), llm))
        run_task(task_id, Deps(settings, FakeApp(), llm))  # a second start must do nothing
        return store.get_task(task_id), store

    return go


def test_triage_reads_the_clone_then_comments_and_labels(run, gh, llm):
    llm.script = [asks("read_file", path="roman.py"), asks("search_issues", query="roman")]
    llm.script.append(answers(TRIAGE))
    task, store = run()

    assert task["status"] == "done"
    assert gh.comments == [(1, "### Azazel triage\n\n**Summary**: 4 gives IIII.")]
    assert gh.labels == [(1, ["bug"])]  # wontfix is not on the allowlist
    results = [m["content"] for m in llm.seen[-1] if m["role"] == "tool"]
    assert "PAIRS = []" in results[0]
    assert results[1] == "#6 [open] 9 is wrong"

    saved = store.db.execute("select status, steps, prompt_tokens from runs").fetchall()
    assert [tuple(r) for r in saved] == [("done", 3, 30)]
    # system, user, 2 x (call + result), answer
    assert store.db.execute("select count(*) from messages").fetchone()[0] == 7


def test_follow_up_gets_the_thread_and_never_labels(run, gh, llm):
    llm.script = [answers("tests/test_roman.py\nLABELS: bug")]
    task, _ = run(mode="ask", question="which test?")
    assert task["status"] == "done"
    assert gh.comments[0][1].startswith("tests/test_roman.py")
    assert gh.labels == []
    prompt = llm.seen[0][1]["content"]
    assert 'author="ann"' in prompt
    assert "which test?" in prompt


@pytest.mark.parametrize("role", ["read", "none"])
def test_outsiders_are_refused_before_the_model_runs(run, gh, llm, role):
    gh.role = role
    task, _ = run()
    assert task["result"] == "not authorized"
    assert llm.seen == []
    assert len(gh.comments) == 1
    assert gh.comments[0][1].startswith("Only repository members")


def test_step_limit_is_reported_without_labels(run, gh, llm):
    llm.script = [asks("list_files")] * 3
    run()
    assert "stopped early (step_limit)" in gh.comments[0][1]
    assert gh.labels == []


def test_a_crash_marks_the_task_failed_and_hides_the_details(run, gh, llm):
    llm.script = [RuntimeError("secret detail")]
    task, store = run()
    assert task["status"] == "failed"
    assert "secret detail" in task["result"]
    assert store.db.execute("select status from runs").fetchone()[0] == "error"
    assert len(gh.comments) == 1
    assert "secret detail" not in gh.comments[0][1]


def test_clone_leaves_no_token_behind(github_dir, tmp_path):
    dest = tmp_path / "out"
    clone("me/repo", "SECRET_TOKEN", dest)
    assert (dest / "roman.py").exists()
    config = (dest / ".git" / "config").read_text()
    assert "SECRET_TOKEN" not in config
    assert "extraheader" not in config.lower()


def test_refused_token_does_not_touch_saved_logins(tmp_path, monkeypatch):
    """git tells credential helpers to erase the saved login when the server answers 401."""
    seen = []

    class Refuse(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers["Authorization"])
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="x"')
            self.end_headers()

        def log_message(self, *args):
            pass

    calls = tmp_path / "helper-calls"
    config = tmp_path / "gitconfig"
    helper = f"!f() {{ echo $1 >> '{calls}'; echo username=u; echo password=p; }}; f"
    subprocess.run(
        ["git", "config", "--file", str(config), "credential.helper", helper], check=True
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))

    with HTTPServer(("127.0.0.1", 0), Refuse) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        monkeypatch.setattr(jobs, "GITHUB", f"http://127.0.0.1:{server.server_port}")
        with pytest.raises(RuntimeError, match="git clone failed"):
            clone("me/repo", "tok", tmp_path / "out")
        server.shutdown()

    assert any(h and h.startswith("Basic ") for h in seen)  # our token was sent
    assert not calls.exists()


def test_failed_clone(github_dir, tmp_path):
    with pytest.raises(RuntimeError, match="git clone failed"):
        clone("me/missing", "SECRET_TOKEN", tmp_path / "out")
