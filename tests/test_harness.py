import json
import subprocess
import sys

import httpx
import pytest

import harness
from azazel.config import Settings
from azazel.llm import LLMResponse

SPEC = {"expect_labels": ["bug"], "expect_files": ["textkit/roman.py"], "duplicate_of": 0}
DUP = {**SPEC, "expect_labels": ["bug", "duplicate"], "duplicate_of": 1}


def comment(dups="none", heading="**Possible duplicates**"):
    return (
        "**Summary** see #3.\n\n**Relevant files**\n- `textkit/roman.py`\n\n"
        f"{heading} {dups}\n\n**Difficulty** easy, unlike #4"
    )


@pytest.mark.parametrize(
    "heading",
    [
        "**Possible duplicates**",
        "**Possible duplicates:**",
        "**Possible duplicates**:",
        "## Possible duplicates\n",
        "### **Possible duplicates**\n",
    ],
)
def test_duplicates_are_read_from_their_own_section(heading):
    assert harness.score(DUP, comment("#1", heading), ["bug", "duplicate"])["pass"]
    assert harness.score(SPEC, comment("none", heading), ["bug"])["pass"]
    assert not harness.score(SPEC, comment("- **#9** maybe", heading), ["bug"])["duplicate"]


@pytest.mark.parametrize(
    ("spec", "text", "labels", "failed"),
    [
        (SPEC, comment(), ["enhancement"], "labels"),
        (SPEC, comment(), ["bug", "question"], "labels"),
        (SPEC, "**Possible duplicates** none", ["bug"], "files"),
        (DUP, comment("none"), ["bug", "duplicate"], "duplicate"),
        (DUP, comment("#9"), ["bug", "duplicate"], "duplicate"),
        (DUP, comment("#1, #9"), ["bug", "duplicate"], "duplicate"),
    ],
)
def test_each_check_can_fail_alone(spec, text, labels, failed):
    checks = harness.score(spec, text, labels)
    assert [k for k, ok in checks.items() if not ok] == [failed, "pass"]


class FakeLLM:
    """Answers like a good triage, until it runs out of answers."""

    def __init__(self, answers, model="m1"):
        self.left, self.model, self.prompts = answers, model, []

    def chat(self, messages, tools):
        if not self.left:
            raise httpx.ConnectError("429 no quota")
        self.left -= 1
        self.prompts.append(messages[1]["content"])
        return LLMResponse(comment() + "\nLABELS: bug", [], 10, 5)


@pytest.fixture
def run(tmp_path, monkeypatch):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    for name in ("01-a", "02-b"):
        (tasks / f"{name}.toml").write_text(
            f'title = "{name}"\nbody = "x"\nexpect_labels = ["bug"]\n'
            'expect_files = ["textkit/roman.py"]\nduplicate_of = 0\n'
        )
    playground = tmp_path / "pg"
    subprocess.run(
        ["git", "init", "-b", "seeded", str(playground)], check=True, capture_output=True
    )
    monkeypatch.setattr(harness, "get_settings", lambda: Settings(_env_file=None))

    def go(llm, *extra):
        monkeypatch.setattr(harness, "make_llm", lambda s: llm)
        args = ["--playground", playground, "--tasks", tasks, "--results", tmp_path / "out"]
        args += ["--label", "base", "--trials", "2", *extra]
        monkeypatch.setattr(sys, "argv", ["harness.py", *map(str, args)])
        harness.main()
        return harness.load_rows(tmp_path / "out" / "base" / "results.jsonl")

    return go


def test_an_interrupted_run_continues_where_it_stopped(run, capsys):
    rows = run(FakeLLM(3))
    assert [(r["task"], r["trial"]) for r in rows] == [("01-a", 0), ("02-b", 0), ("01-a", 1)]
    assert (rows[0]["predicted"], rows[0]["labels"]) == (["bug"], True)
    assert "1 trials left" in capsys.readouterr().out

    second = FakeLLM(9)
    rows = run(second)
    assert len(second.prompts) == 1
    assert (rows[-1]["task"], rows[-1]["trial"]) == ("02-b", 1)
    assert "| base | m1 | 4 | 100% | 100% | 100% | 100% | 1.0 | 15 |" in capsys.readouterr().out


def test_a_label_cannot_mix_models(run):
    run(FakeLLM(1))
    with pytest.raises(SystemExit, match="Use a new --label for m2"):
        run(FakeLLM(1, model="m2"))


def test_only_earlier_issues_are_visible(tmp_path):
    seen = {}

    class Searcher:
        model = "m"

        def chat(self, messages, tools):
            if messages[-1]["role"] == "tool":
                seen["result"] = messages[-1]["content"]
                return LLMResponse("ok", [], 1, 1)
            call = {"id": "c", "function": {"name": "search_issues", "arguments": '{"query":"x"}'}}
            data = {"choices": [{"message": {"content": None, "tool_calls": [call]}}]}
            return harness.LLMClient._parse(data)

    tasks = [{**SPEC, "number": n, "state": "open", "title": "x", "body": ""} for n in (1, 2, 3)]
    harness.run_trial(
        tasks[1], tasks, tmp_path, Searcher(), Settings(_env_file=None), tmp_path / "t.jsonl"
    )
    assert seen["result"] == "#1 [open] x"


def test_wrong_branch_is_refused(tmp_path):
    subprocess.run(["git", "init", "-b", "main", str(tmp_path)], check=True, capture_output=True)
    with pytest.raises(SystemExit, match="seeded"):
        harness.check_playground(tmp_path)


def test_real_task_files_are_valid():
    from azazel.agent.prompts import LABELS

    tasks = harness.load_tasks(harness.Path(__file__).parent.parent / "evals" / "tasks")
    assert [t["number"] for t in tasks] == list(range(1, len(tasks) + 1))
    for t in tasks:
        assert json.dumps(t)
        assert set(t["expect_labels"]) <= set(LABELS)
        assert t["duplicate_of"] < t["number"]
