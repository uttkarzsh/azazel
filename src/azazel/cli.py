import argparse
import time
import tomllib
from pathlib import Path

from azazel.agent.loop import Agent
from azazel.agent.prompts import initial_messages, parse_labels, triage_task
from azazel.config import get_settings
from azazel.llm import make_llm
from azazel.tools.fs import Workspace, fs_tools
from azazel.tools.git import git_tools
from azazel.tools.registry import Registry
from azazel.trace import Tracer


def main() -> None:
    p = argparse.ArgumentParser(prog="azazel")
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("triage", help="triage one issue against a local repo")
    t.add_argument(
        "issue", type=Path, help="an issue file, e.g. evals/tasks/01-roman-subtractive.toml"
    )
    t.add_argument("--repo", type=Path, default=Path("."))
    args = p.parse_args()

    s = get_settings()
    spec = tomllib.loads(args.issue.read_text())
    number = int(args.issue.stem.split("-")[0])
    repo = args.repo.resolve()
    tracer = Tracer(s.runs_dir / f"{int(time.time())}.jsonl")
    agent = Agent(
        make_llm(s),
        Registry([*fs_tools(Workspace(repo)), *git_tools(repo)]),
        tracer,
        max_steps=s.max_steps,
        max_run_tokens=s.max_run_tokens,
        tool_output_chars=s.tool_output_chars,
    )
    result = agent.run(initial_messages(triage_task(spec["title"], spec["body"], number)))
    tracer.close()

    comment, labels = parse_labels(result.final)
    tokens = result.prompt_tokens + result.completion_tokens
    print(f"\n[{result.status}] {result.steps} steps, {tokens} tokens")
    print(comment)
    print(f"\nlabels: {labels}\ntrace: {tracer.path}")
