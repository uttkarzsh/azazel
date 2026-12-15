import httpx
import pytest

from azazel import llm
from azazel.llm import LLMClient, LLMResponse, ToolCall

OK = {
    "choices": [{"message": {"content": "hi"}}],
    "usage": {"prompt_tokens": 3, "completion_tokens": 1},
}


@pytest.fixture
def sleeps(monkeypatch):
    waits = []
    monkeypatch.setattr(llm.time, "sleep", waits.append)
    return waits


def client_for(*responses):
    """An LLMClient that plays back canned HTTP responses."""
    queue = list(responses)
    client = LLMClient("https://llm.test/v1", "key", "model")
    client._http = httpx.Client(
        base_url="https://llm.test/v1", transport=httpx.MockTransport(lambda _: queue.pop(0))
    )
    return client


def replayed_arguments(raw):
    msg = LLMResponse(None, [ToolCall("c1", "read_file", raw)], 0, 0).as_message()
    return msg["tool_calls"][0]["function"]["arguments"]


def test_valid_arguments_are_replayed_unchanged():
    assert replayed_arguments('{"path": "a.py"}') == '{"path": "a.py"}'


@pytest.mark.parametrize("raw", ['{"path": ', "", "[1]", '"a.py"', "null"])
def test_bad_arguments_are_replayed_as_empty_object(raw):
    assert replayed_arguments(raw) == "{}"


def test_bad_arguments_stay_visible_to_the_registry():
    call = {"id": "c1", "function": {"name": "read_file", "arguments": '{"path": '}}
    data = {"choices": [{"message": {"content": None, "tool_calls": [call]}}]}
    resp = client_for(httpx.Response(200, json=data)).chat([], [])
    assert resp.tool_calls[0].arguments == '{"path": '


def test_retries_429_then_succeeds(sleeps):
    client = client_for(
        httpx.Response(429, headers={"retry-after": "2"}),
        httpx.Response(429),
        httpx.Response(200, json=OK),
    )
    assert client.chat([], []).content == "hi"
    assert sleeps == [2.0, 10.0]


def test_gives_up_after_max_attempts(sleeps):
    client = client_for(*[httpx.Response(429) for _ in range(llm.MAX_ATTEMPTS)])
    with pytest.raises(httpx.HTTPStatusError, match="429"):
        client.chat([], [])
    assert sleeps == [5.0, 10.0, 20.0]


def test_other_errors_are_not_retried(sleeps):
    with pytest.raises(httpx.HTTPStatusError, match="400 from the LLM API: bad tool schema"):
        client_for(httpx.Response(400, text="bad tool schema")).chat([], [])
    assert sleeps == []
