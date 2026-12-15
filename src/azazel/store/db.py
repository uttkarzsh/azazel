import json
import sqlite3
from pathlib import Path
from typing import Any
from uuid import uuid4

SCHEMA = """
create table if not exists tasks (
  id              text primary key,
  repo            text not null,                     -- 'owner/name'
  issue_number    integer not null,
  installation_id integer not null,
  sender          text not null,
  mode            text not null check (mode in ('triage', 'ask')),
  title           text not null default '',
  body            text not null default '',
  question        text not null default '',
  status          text not null default 'queued'
                  check (status in ('queued', 'running', 'done', 'failed')),
  result          text,
  dedupe_key      text unique,                       -- X-GitHub-Delivery: redelivery is a no-op
  created_at      text not null default (datetime('now')),
  updated_at      text not null default (datetime('now'))
);

create table if not exists runs (
  id                text primary key,
  task_id           text not null references tasks(id),
  status            text not null default 'running'
                    check (status in ('running', 'done', 'step_limit', 'budget', 'error')),
  model             text not null,
  steps             integer not null default 0,
  prompt_tokens     integer not null default 0,
  completion_tokens integer not null default 0,
  final             text,
  error             text,
  started_at        text not null default (datetime('now')),
  finished_at       text
);

create table if not exists messages (               -- full history of every run
  run_id  text not null references runs(id),
  seq     integer not null,
  body    text not null,                            -- JSON of one chat message
  primary key (run_id, seq)
);
"""


class Store:
    """One Store per thread: open a new one in each background job."""

    def __init__(self, path: Path | str) -> None:
        self.db = sqlite3.connect(path, isolation_level=None)  # autocommit
        self.db.row_factory = sqlite3.Row
        self.db.execute("pragma journal_mode = wal")  # readers and a writer can share the file
        self.db.execute("pragma foreign_keys = on")
        self.db.execute("pragma busy_timeout = 5000")
        self.db.executescript(SCHEMA)

    def create_task(self, **fields: Any) -> str | None:
        """Returns the new id, or None if dedupe_key was already seen."""
        tid = uuid4().hex
        cols = ["id", *fields]
        # column names come from our own code, values are always bound
        sql = f"insert into tasks ({', '.join(cols)}) values ({', '.join('?' * len(cols))})"  # noqa: S608
        try:
            self.db.execute(sql, [tid, *fields.values()])
        except sqlite3.IntegrityError:
            return None
        return tid

    def get_task(self, task_id: str) -> sqlite3.Row:
        row = self.db.execute("select * from tasks where id = ?", (task_id,)).fetchone()
        if row is None:
            raise KeyError(task_id)
        return row

    def update_task(self, task_id: str, **fields: Any) -> None:
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(
            f"update tasks set {sets}, updated_at = datetime('now') where id = ?",  # noqa: S608
            [*fields.values(), task_id],
        )

    def claim(self, task_id: str, from_status: str, to_status: str) -> bool:
        """Compare-and-set on status. Only one job can win."""
        cur = self.db.execute(
            "update tasks set status = ?, updated_at = datetime('now') where id = ? and status = ?",
            (to_status, task_id, from_status),
        )
        return cur.rowcount == 1

    def requeue_stuck(self) -> list[str]:
        """On startup (single process): whatever a restart interrupted gets run again."""
        self.db.execute("update tasks set status = 'queued' where status = 'running'")
        return [
            r["id"]
            for r in self.db.execute(
                "select id from tasks where status = 'queued' order by created_at"
            )
        ]

    def start_run(self, task_id: str, model: str) -> str:
        rid = uuid4().hex
        self.db.execute(
            "insert into runs (id, task_id, model) values (?, ?, ?)", (rid, task_id, model)
        )
        return rid

    def finish_run(
        self,
        run_id: str,
        status: str,
        *,
        final: str = "",
        error: str = "",
        steps: int = 0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
    ) -> None:
        self.db.execute(
            "update runs set status = ?, final = ?, error = ?, finished_at = datetime('now'),"
            " steps = ?, prompt_tokens = ?, completion_tokens = ? where id = ?",
            (status, final, error, steps, prompt_tokens, completion_tokens, run_id),
        )

    def append_message(self, run_id: str, msg: dict[str, Any]) -> None:
        self.db.execute(
            "insert into messages (run_id, seq, body)"
            " values (?, (select coalesce(max(seq), 0) + 1 from messages where run_id = ?), ?)",
            (run_id, run_id, json.dumps(msg)),
        )
