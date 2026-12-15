import json
import time
from pathlib import Path
from typing import Any


class Tracer:
    """Append-only JSONL log: one line per LLM call or tool call."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._f = path.open("a", encoding="utf-8")

    def log(self, kind: str, **data: Any) -> None:
        record = {"ts": round(time.time(), 3), "kind": kind, **data}
        self._f.write(json.dumps(record, default=str) + "\n")
        self._f.flush()  # a crash should never lose the step that caused it

    def close(self) -> None:
        self._f.close()
