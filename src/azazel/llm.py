import json
import time
from dataclasses import dataclass
from typing import Any

import httpx

from azazel.config import Settings

Message = dict[str, Any]

MAX_ATTEMPTS = 4  # on 429 only
MAX_WAIT_S = 60.0


@dataclass(slots=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON string, exactly as the model produced it


@dataclass(slots=True)
class LLMResponse:
    content: str | None
    tool_calls: list[ToolCall]
    prompt_tokens: int
    completion_tokens: int

    def as_message(self) -> Message:
        """The assistant turn to append to history (only the fields every provider accepts)."""
        msg: Message = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": c.id,
                    "type": "function",
                    "function": {"name": c.name, "arguments": _safe_arguments(c.arguments)},
                }
                for c in self.tool_calls
            ]
        return msg


def _safe_arguments(raw: str) -> str:
    """Providers reject a history with invalid tool arguments, so never replay bad ones."""
    try:
        return raw if isinstance(json.loads(raw), dict) else "{}"
    except json.JSONDecodeError:
        return "{}"


def _retry_wait(r: httpx.Response, attempt: int) -> float:
    """Seconds to wait after a 429: the server's Retry-After if it sent one, else 5, 10, 20."""
    try:
        wait = float(r.headers["retry-after"])
    except (KeyError, ValueError):
        wait = 5.0 * 2**attempt
    return min(max(wait, 0.0), MAX_WAIT_S)


class LLMClient:
    """Minimal OpenAI-compatible chat client with tool calling."""

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 120.0) -> None:
        self.model = model
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
        )

    def chat(self, messages: list[Message], tools: list[dict[str, Any]]) -> LLMResponse:
        body: dict[str, Any] = {"model": self.model, "messages": messages}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        r = self._http.post("/chat/completions", json=body)
        for attempt in range(MAX_ATTEMPTS - 1):
            if r.status_code != 429:
                break
            time.sleep(_retry_wait(r, attempt))
            r = self._http.post("/chat/completions", json=body)
        if r.is_error:  # raise_for_status() would drop the body, which says what went wrong
            msg = f"{r.status_code} from the LLM API: {r.text[:500]}"
            raise httpx.HTTPStatusError(msg, request=r.request, response=r)
        return self._parse(r.json())

    @staticmethod
    def _parse(data: dict[str, Any]) -> LLMResponse:
        msg: dict[str, Any] = data["choices"][0]["message"]
        raw_calls: list[dict[str, Any]] = msg.get("tool_calls") or []
        calls = [
            ToolCall(c["id"], c["function"]["name"], c["function"].get("arguments") or "{}")
            for c in raw_calls
        ]
        usage: dict[str, Any] = data.get("usage") or {}
        return LLMResponse(
            msg.get("content"),
            calls,
            usage.get("prompt_tokens", 0),
            usage.get("completion_tokens", 0),
        )


def make_llm(s: Settings) -> LLMClient:
    return LLMClient(
        s.llm_base_url, s.llm_api_key.get_secret_value(), s.llm_model, timeout=s.llm_timeout_s
    )
