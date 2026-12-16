"""Run every triage eval N times against the local playground.

usage: uv run python evals/harness.py --playground ../roman-num-azazel --trials 3 --label baseline

Results go to evals/results/<label>/. If the model stops answering (rate limit, daily quota),
run the same command again: finished trials are kept and only the missing ones run. With every
trial done it just prints the report.
"""

import argparse
import json
import re
import subprocess
import sys
import time
import tomllib
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx

from azazel.agent.loop import Agent
from azazel.agent.prompts import initial_messages, parse_labels, triage_task
from azazel.config import Settings, get_settings
from azazel.llm import LLMClient, make_llm
from azazel.tools.fs import Workspace, fs_tools
from azazel.tools.git import git_tools
from azazel.tools.issues import LocalIssues, issue_tools
from azazel.tools.registry import Registry
from azazel.trace import Tracer

Row = dict[str, Any]

# a section starts with "## Name", "**Name**", "**Name:**" or "**Name**:"
HEADING = r"^[ \t]*(?:#+[ \t]*\**|\*\*)[ \t]*"


def load_tasks(d: Path) -> list[Row]:
    """NN-name.toml is issue #NN, matching what create_issues.py made on GitHub."""
    return [
        {
            **tomllib.loads(f.read_text()),
            "id": f.stem,
            "number": int(f.stem.split("-")[0]),
            "state": "open",
        }
        for f in sorted(d.glob("*.toml"))
    ]


def section(md: str, name: str) -> str:
    m = re.search(rf"{HEADING}{name}\b(.*?)(?={HEADING}[a-z]|\Z)", md, re.S | re.I | re.M)
    return m.group(1) if m else ""


def score(spec: Row, comment: str, labels: list[str]) -> dict[str, bool]:
    dups = {int(x) for x in re.findall(r"#(\d+)", section(comment, "Possible duplicates"))}
    want = {spec["duplicate_of"]} if spec.get("duplicate_of") else set[int]()
    checks = {
        "labels": set(labels) == set(spec["expect_labels"]),
        "files": all(f in comment for f in spec["expect_files"]),
        "duplicate": dups == want,  # a wrong extra guess counts as a failure too
    }
    return {**checks, "pass": all(checks.values())}


def run_trial(
    spec: Row, tasks: list[Row], playground: Path, llm: LLMClient, s: Settings, trace: Path
) -> Row:
    # Only issues filed before this one, like on GitHub when a new issue arrives.
    # Otherwise #1 could rightly point at its own later duplicate, #6.
    earlier = LocalIssues([t for t in tasks if t["number"] < spec["number"]])
    tools = [
        *fs_tools(Workspace(playground)),
        *git_tools(playground),
        *issue_tools(earlier, spec["number"]),
    ]
    trace.unlink(missing_ok=True)  # left over from an interrupted trial
    tracer = Tracer(trace)
    agent = Agent(
        llm,
        Registry(tools),
        tracer,
        max_steps=s.max_steps,
        max_run_tokens=s.max_run_tokens,
        tool_output_chars=s.tool_output_chars,
    )
    start = time.monotonic()
    try:
        res = agent.run(initial_messages(triage_task(spec["title"], spec["body"], spec["number"])))
    finally:
        tracer.close()
    comment, labels = parse_labels(res.final)
    checks = score(spec, comment, labels)
    if res.status != "done":
        checks = dict.fromkeys(checks, False)
    return {
        "status": res.status,
        "predicted": labels,  # "labels" is the pass/fail check below
        **checks,
        "steps": res.steps,
        "tokens": res.prompt_tokens + res.completion_tokens,
        "seconds": round(time.monotonic() - start, 1),
    }


def load_rows(results: Path) -> list[Row]:
    return [json.loads(x) for x in results.read_text().splitlines()] if results.exists() else []


def report(label: str, rows: list[Row]) -> str:
    """Per-task results, then one line for the eval log."""

    def rate(some: list[Row], key: str) -> str:
        return f"{sum(r[key] for r in some)}/{len(some)}"

    by_task: dict[str, list[Row]] = defaultdict(list)
    for r in rows:
        by_task[r["task"]].append(r)
    checks = ("pass", "labels", "files", "duplicate")
    lines = ["| Task | Pass | Labels | Files | Duplicates |", "| --- | --- | --- | --- | --- |"]
    for task, some in sorted(by_task.items()):
        lines.append(f"| {task} | {' | '.join(rate(some, k) for k in checks)} |")

    n = len(rows)
    percent = " | ".join(f"{100 * sum(r[k] for r in rows) / n:.0f}%" for k in checks)
    steps, tokens = (sum(r[k] for r in rows) / n for k in ("steps", "tokens"))
    lines += [
        "",
        "| Label | Model | Trials | Pass | Labels | Files | Duplicates | Avg steps | Avg tokens |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        f"| {label} | {rows[0]['model']} | {n} | {percent} | {steps:.1f} | {tokens:.0f} |",
    ]
    return "\n".join(lines)


def check_playground(path: Path) -> None:
    def git(*args: str) -> str:
        cmd = ["git", "-C", str(path), *args]
        return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()

    if git("branch", "--show-current") != "seeded" or git("status", "--porcelain"):
        sys.exit(f"{path} must be on a clean 'seeded' branch, or the bugs are not there")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--playground", type=Path, required=True)
    p.add_argument("--tasks", type=Path, default=Path("evals/tasks"))
    p.add_argument("--results", type=Path, default=Path("evals/results"))
    p.add_argument("--trials", type=int, default=3)
    p.add_argument("--label", required=True, help="what you changed, e.g. 'shorter-searches'")
    p.add_argument("--only", help="run a single task id")
    a = p.parse_args()

    playground = a.playground.resolve()
    check_playground(playground)
    s = get_settings()
    llm = make_llm(s)
    tasks = load_tasks(a.tasks)
    out: Path = a.results / a.label
    out.mkdir(parents=True, exist_ok=True)
    results = out / "results.jsonl"

    rows = load_rows(results)
    if other := {r["model"] for r in rows} - {llm.model}:
        sys.exit(f"'{a.label}' was started with {other.pop()}. Use a new --label for {llm.model}.")
    done = {(r["task"], r["trial"]) for r in rows}
    todo = [
        (spec, trial)
        for trial in range(a.trials)  # whole rounds first, so a partial run covers every task
        for spec in tasks
        if (spec["id"], trial) not in done and a.only in (None, spec["id"])
    ]

    for i, (spec, trial) in enumerate(todo):
        trace = out / "traces" / f"{spec['id']}-{trial}.jsonl"
        try:
            result = run_trial(spec, tasks, playground, llm, s, trace)
        except httpx.HTTPError as e:
            print(f"\nstopped at {spec['id']}: {e}")
            print(f"{len(todo) - i} trials left. Run the same command again to continue.\n")
            break
        row = {"task": spec["id"], "trial": trial, "model": llm.model, **result}
        with results.open("a") as f:
            f.write(json.dumps(row) + "\n")
        rows.append(row)
        failed = [k for k in ("labels", "files", "duplicate") if not row[k]]
        verdict = "pass" if row["pass"] else f"FAIL ({', '.join(failed)})"
        print(f"{spec['id']} #{trial}: {verdict}, {row['steps']} steps", flush=True)

    if rows:
        print(report(a.label, rows))


if __name__ == "__main__":
    main()
