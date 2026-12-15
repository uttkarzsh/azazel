import json

import pytest

from azazel.agent.loop import EMPTY_REPLY, Agent
from azazel.agent.prompts import initial_messages
from azazel.llm import LLMResponse, ToolCall
from azazel.tools.fs import Workspace, fs_tools
from azazel.tools.registry import Registry
from azazel.trace import Tracer


class ScriptedLLM:
    """Plays back canned responses: lets us test the loop without a model."""

    model = "scripted"

    def __init__(self, script):
        self.script, self.seen = list(script), []

    def chat(self, messages, tools):
        self.seen.append([dict(m) for m in messages])
        return self.script.pop(0)


def call(i, name, **args):
    return ToolCall(f"c{i}", name, json.dumps(args))


def asks(*calls):
    """A model turn that only calls tools. Every turn costs 10 + 5 tokens."""
    return LLMResponse(None, list(calls), 10, 5)


def answers(text):
    return LLMResponse(text, [], 10, 5)


def tool_results(messages):
    return {m["tool_call_id"]: m["content"] for m in messages if m["role"] == "tool"}


@pytest.fixture
def trace_path(tmp_path):
    return tmp_path / "trace.jsonl"


@pytest.fixture
def make_agent(tmp_path, trace_path):
    repo = tmp_path / "repo"
    (repo / "textkit").mkdir(parents=True)
    (repo / "textkit" / "roman.py").write_text("def to_roman(n):\n    return 'I' * n\n")

    def make(*script, **limits):
        registry = Registry(fs_tools(Workspace(repo)))
        return Agent(ScriptedLLM(script), registry, Tracer(trace_path), **limits)

    return make


def test_every_call_gets_a_result(make_agent):
    agent = make_agent(
        asks(call(1, "list_files")),
        asks(
            call(2, "read_file", path="textkit/roman.py"),
            call(3, "search_code", pattern="def "),
        ),
        answers("It converts integers to Roman numerals.\nLABELS: question"),
    )
    res = agent.run(initial_messages("what does roman.py do?"))

    assert res.status == "done"
    assert res.final.startswith("It converts")
    assert (res.steps, res.prompt_tokens, res.completion_tokens) == (3, 30, 15)

    last = agent.llm.seen[-1]
    asked = [c["id"] for m in last if m["role"] == "assistant" for c in m.get("tool_calls", [])]
    answered = [m["tool_call_id"] for m in last if m["role"] == "tool"]
    assert asked == answered == ["c1", "c2", "c3"]
    results = tool_results(last)
    assert results["c1"] == "textkit/roman.py"
    assert "return 'I' * n" in results["c2"]
    assert results["c3"] == "textkit/roman.py:1: def to_roman(n):"


def test_failed_calls_reach_the_model_and_the_run_continues(make_agent):
    agent = make_agent(
        asks(
            call(1, "rm_rf"),
            ToolCall("c2", "read_file", '{"path": '),
            call(3, "read_file", file="a.py"),
            call(4, "read_file", path="../secret"),
        ),
        answers("done"),
    )
    assert agent.run(initial_messages("go")).status == "done"

    last = agent.llm.seen[-1]
    results = tool_results(last)
    assert list(results) == ["c1", "c2", "c3", "c4"]
    assert all(text.startswith("error: ") for text in results.values())
    assistant = next(m for m in last if m["role"] == "assistant")
    for c in assistant["tool_calls"]:  # providers answer 400 if the history holds broken JSON
        assert isinstance(json.loads(c["function"]["arguments"]), dict)


@pytest.mark.parametrize("blank", [None, "", " \n"])
def test_an_empty_reply_is_not_an_answer(make_agent, blank):
    agent = make_agent(answers(blank), answers("LABELS: bug"))
    res = agent.run(initial_messages("go"))
    assert (res.status, res.final, res.steps) == ("done", "LABELS: bug", 2)
    assert agent.llm.seen[-1][-1] == {"role": "user", "content": EMPTY_REPLY}


def test_only_empty_replies_hit_the_step_limit(make_agent):
    res = make_agent(*[answers(None)] * 3, max_steps=3).run(initial_messages("go"))
    assert res.status == "step_limit"


def test_stops_at_the_step_limit(make_agent):
    agent = make_agent(*[asks(call(i, "list_files")) for i in range(5)], max_steps=3)
    res = agent.run(initial_messages("go"))
    assert (res.status, res.steps) == ("step_limit", 3)
    assert len(agent.llm.seen) == 3


def test_stops_when_the_token_budget_is_spent(make_agent):
    agent = make_agent(*[asks(call(i, "list_files")) for i in range(5)], max_run_tokens=30)
    res = agent.run(initial_messages("go"))
    assert (res.status, res.steps) == ("budget", 2)


def test_long_tool_output_is_truncated(make_agent):
    agent = make_agent(
        asks(call(1, "read_file", path="textkit/roman.py")), answers("ok"), tool_output_chars=20
    )
    agent.run(initial_messages("go"))
    assert "chars truncated" in tool_results(agent.llm.seen[-1])["c1"]


def test_every_new_message_is_reported_and_traced(make_agent, trace_path):
    saved = []
    agent = make_agent(asks(call(1, "list_files")), answers("ok"), on_message=saved.append)
    messages = initial_messages("go")
    agent.run(messages)
    assert saved == messages[2:]
    assert [m["role"] for m in saved] == ["assistant", "tool", "assistant"]
    kinds = [json.loads(line)["kind"] for line in trace_path.read_text().splitlines()]
    assert kinds == ["llm", "tool", "llm"]
