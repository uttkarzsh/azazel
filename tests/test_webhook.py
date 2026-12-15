import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from azazel.config import Settings
from azazel.gh.webhook import parse_command, verify_signature
from azazel.server import app as server
from azazel.store.db import Store

SECRET = b"test-secret"


def sign(body, secret=SECRET):
    return "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()


def payload(action, **extra):
    return {
        "action": action,
        "issue": {"number": 4, "title": "Broken", "body": None},
        "repository": {"full_name": "me/repo"},
        "installation": {"id": 99},
        "sender": {"login": "me", "type": "User"},
        **extra,
    }


def labeled(name="azazel", **extra):
    return payload("labeled", label={"name": name}, **extra)


def comment(text, **extra):
    return payload("created", comment={"body": text}, **extra)


# --- signature ---


def test_good_signature():
    assert verify_signature(SECRET, b"{}", sign(b"{}"))


@pytest.mark.parametrize(
    "header", [None, "", "sha256=", "sha256=é", sign(b"{}")[7:], sign(b"{}", b"other-secret")]
)
def test_bad_signatures(header):
    assert not verify_signature(SECRET, b"{}", header)


def test_tampered_body():
    assert not verify_signature(SECRET, b'{"a": 2}', sign(b'{"a": 1}'))


# --- commands ---


def test_label_starts_a_triage():
    cmd = parse_command("issues", labeled())
    assert (cmd.mode, cmd.repo, cmd.issue_number) == ("triage", "me/repo", 4)
    assert (cmd.title, cmd.body, cmd.installation_id, cmd.sender) == ("Broken", "", 99, "me")


@pytest.mark.parametrize(
    ("text", "mode", "question"),
    [
        ("/azazel", "triage", ""),
        ("  /Azazel triage\n", "triage", ""),
        ("/azazel retry", "triage", ""),
        ("/azazel retry with python 3.13?", "ask", "retry with python 3.13?"),
        ("/azazel why does this fail?", "ask", "why does this fail?"),
        ("/azazel\nwhich test?", "ask", "which test?"),
    ],
)
def test_comment_commands(text, mode, question):
    cmd = parse_command("issue_comment", comment(text))
    assert (cmd.mode, cmd.question) == (mode, question)


BOT = {"login": "azazel-gh[bot]", "type": "Bot"}
PULL_REQUEST = {"number": 5, "pull_request": {}}


@pytest.mark.parametrize(
    ("event", "body"),
    [
        ("issues", labeled("bug")),
        ("issues", payload("opened")),
        ("issue_comment", comment("looks broken to me")),
        ("issue_comment", comment("please run /azazel")),
        ("issue_comment", comment("/azazelfoo")),
        ("issue_comment", comment("/azazel-gh hello")),
        ("issue_comment", comment(None)),
        ("issue_comment", {**comment("/azazel"), "action": "edited"}),
        ("issue_comment", comment("/azazel", sender=BOT)),
        ("issue_comment", comment("/azazel", issue=PULL_REQUEST)),
        ("ping", {"zen": "hi"}),
    ],
)
def test_everything_else_is_ignored(event, body):
    assert parse_command(event, body) is None


# --- endpoint ---


@pytest.fixture
def settings(tmp_path):
    key = tmp_path / "key.pem"
    key.write_text("dummy")
    return Settings(
        _env_file=None,
        db_path=tmp_path / "test.db",
        runs_dir=tmp_path / "runs",
        github_app_id="1",
        github_private_key_path=key,
        github_webhook_secret=SECRET.decode(),
    )


@pytest.fixture
def started(monkeypatch, settings):
    """Ids of the tasks the server tried to run. Nothing really runs."""
    ids = []
    monkeypatch.setattr(server, "get_settings", lambda: settings)
    monkeypatch.setattr(server, "run_task", lambda task_id, deps: ids.append(task_id))
    return ids


@pytest.fixture
def send(started):
    with TestClient(server.app) as client:

        def post(body, *, event="issues", delivery="d1", signature=None):
            raw = json.dumps(body).encode()
            headers = {
                "X-GitHub-Event": event,
                "X-GitHub-Delivery": delivery,
                "X-Hub-Signature-256": signature or sign(raw),
            }
            return client.post("/webhook", content=raw, headers=headers)

        yield post


def test_bad_signature_gets_401_and_stores_nothing(send, started, settings):
    assert send(labeled(), signature="sha256=nope").status_code == 401
    assert started == []
    assert Store(settings.db_path).requeue_stuck() == []


def test_new_delivery_is_stored_and_started(send, started, settings):
    r = send(comment("/azazel why?"), event="issue_comment")
    assert r.status_code == 202
    task_id = r.json()["task_id"]
    assert started == [task_id]
    task = Store(settings.db_path).get_task(task_id)
    assert (task["mode"], task["question"], task["status"]) == ("ask", "why?", "queued")


def test_redelivery_is_a_no_op(send, started):
    send(labeled(), delivery="same")
    r = send(labeled(), delivery="same")
    assert (r.status_code, r.json()) == (202, {"duplicate": True})
    assert len(started) == 1


def test_ignored_event(send, started):
    assert send(labeled("bug")).json() == {"ignored": True}
    assert started == []


def test_stuck_tasks_run_again_on_startup(started, settings):
    store = Store(settings.db_path)
    fields = {"repo": "me/repo", "issue_number": 1, "installation_id": 9, "sender": "me"}
    stuck = store.create_task(**fields, mode="triage", dedupe_key="a")
    finished = store.create_task(**fields, mode="triage", dedupe_key="b")
    store.claim(stuck, "queued", "running")
    store.update_task(finished, status="done")
    with TestClient(server.app):
        pass
    assert started == [stuck]


def test_refuses_to_start_without_a_secret(started, settings):
    settings.github_webhook_secret = type(settings.github_webhook_secret)("")
    with pytest.raises(RuntimeError, match="WEBHOOK_SECRET"), TestClient(server.app):
        pass
