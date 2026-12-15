import json

import pytest

from azazel.store.db import Store

TASK = {
    "repo": "me/repo",
    "issue_number": 1,
    "installation_id": 9,
    "sender": "me",
    "mode": "triage",
}


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "test.db")


def test_same_dedupe_key_creates_one_task(store):
    assert store.create_task(**TASK, dedupe_key="a")
    assert store.create_task(**TASK, dedupe_key="a") is None
    assert store.create_task(**TASK, dedupe_key="b")


def test_only_one_job_can_claim_a_task(store):
    task_id = store.create_task(**TASK)
    assert store.claim(task_id, "queued", "running")
    assert not store.claim(task_id, "queued", "running")
    assert store.get_task(task_id)["status"] == "running"


def test_unknown_task(store):
    with pytest.raises(KeyError):
        store.get_task("nope")


def test_run_and_messages_are_saved_in_order(store):
    run_id = store.start_run(store.create_task(**TASK), "a-model")
    messages = [{"role": "user", "content": "hi 🎉"}, {"role": "assistant", "content": None}]
    for m in messages:
        store.append_message(run_id, m)
    store.finish_run(run_id, "done", final="ok", steps=2, prompt_tokens=10, completion_tokens=5)

    rows = store.db.execute(
        "select seq, body from messages where run_id = ? order by seq", [run_id]
    )
    assert [(r["seq"], json.loads(r["body"])) for r in rows] == list(enumerate(messages, 1))
    run = store.db.execute("select * from runs where id = ?", [run_id]).fetchone()
    assert (run["status"], run["steps"], run["prompt_tokens"]) == ("done", 2, 10)
    assert run["finished_at"]
