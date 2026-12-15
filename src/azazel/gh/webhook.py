import hashlib
import hmac
import re
from dataclasses import dataclass
from typing import Any, Literal

LABEL = "azazel"
COMMAND = re.compile(r"/azazel(?![\w-])", re.I)  # not /azazelfoo or /azazel-gh


def verify_signature(secret: bytes, body: bytes, header: str | None) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
    # constant time: no timing side channel. Bytes, because str raises on non-ASCII input
    return hmac.compare_digest(expected.encode(), header.encode())


@dataclass(slots=True)
class Command:
    mode: Literal["triage", "ask"]
    repo: str
    issue_number: int
    title: str
    body: str
    installation_id: int
    sender: str
    question: str = ""


def parse_command(event: str, p: dict[str, Any]) -> Command | None:
    """Turn a webhook payload into a command, or None to ignore it."""
    sender: dict[str, Any] = p.get("sender") or {}
    if sender.get("type") == "Bot":  # never react to bots, ourselves included (no loops)
        return None
    issue: dict[str, Any] = p.get("issue") or {}
    if not issue or "pull_request" in issue:  # issues only, not PR comments
        return None

    label: dict[str, Any] = p.get("label") or {}
    mode: Literal["triage", "ask"] | None = None
    question = ""
    if event == "issues" and p.get("action") == "labeled" and label.get("name") == LABEL:
        mode = "triage"
    elif event == "issue_comment" and p.get("action") == "created":
        text = (p["comment"]["body"] or "").strip()
        if m := COMMAND.match(text):
            rest = text[m.end() :].strip()
            is_triage = rest.lower() in ("", "triage", "retry")
            mode, question = ("triage", "") if is_triage else ("ask", rest)
    if mode is None:
        return None

    return Command(
        mode=mode,
        repo=p["repository"]["full_name"],
        issue_number=issue["number"],
        title=issue.get("title") or "",
        body=issue.get("body") or "",
        installation_id=p["installation"]["id"],
        sender=sender.get("login", ""),
        question=question,
    )
