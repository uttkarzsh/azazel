import json
import subprocess
import time

import pytest

from azazel.tools import fs
from azazel.tools.fs import Workspace, fs_tools
from azazel.tools.git import git_tools
from azazel.tools.registry import Registry, Tool, truncate
from azazel.trace import Tracer


@pytest.fixture
def repo(tmp_path):
    """A git repo with a fake token in .git/config and a secret file next to the repo."""
    root = tmp_path / "repo"
    (root / "textkit").mkdir(parents=True)
    (root / "textkit" / "roman.py").write_text("def to_roman(n):\n    return 'I' * n\n")
    (tmp_path / "outside.txt").write_text("TOP_SECRET\n")

    def git(*args):
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(["git", "-C", str(root), *identity, *args], check=True, capture_output=True)

    git("init")
    git("add", ".")
    git("commit", "-m", "add roman")
    with (root / ".git" / "config").open("a") as f:
        f.write("[x]\n\ttoken = TOP_SECRET\n")
    return root


@pytest.fixture
def run(repo):
    registry = Registry([*fs_tools(Workspace(repo)), *git_tools(repo)])
    return lambda name, **args: registry.run(name, json.dumps(args), 8_000)


def test_read_file_numbers_lines(run):
    out = run("read_file", path="textkit/roman.py", start_line=2)
    assert out == "textkit/roman.py (lines 2-2 of 2)\n    2 |     return 'I' * n"


def test_list_files_skips_git(run):
    assert run("list_files") == "textkit/roman.py"


def test_search_code_in_a_directory_or_a_single_file(run):
    hit = "textkit/roman.py:1: def to_roman(n):"
    assert run("search_code", pattern="def ") == hit
    assert run("search_code", pattern="def ", path="textkit/roman.py") == hit
    assert run("search_code", pattern="nothing here") == "no matches"


def test_slow_patterns_are_stopped(run, repo, monkeypatch):
    monkeypatch.setattr(fs, "SEARCH_TIMEOUT_S", 0.2)
    (repo / "a.txt").write_text(("a" * 60 + "!\n") * 3)
    start = time.monotonic()
    assert "took too long" in run("search_code", pattern="(a|aa)+$", path="a.txt")
    assert time.monotonic() - start < 2


def test_recent_commits(run):
    assert run("recent_commits", path="textkit").endswith("t: add roman")


@pytest.mark.parametrize(
    "path",
    [
        "../outside.txt",
        "/etc/passwd",
        ".git/config",
        ".GIT/config",
        "textkit/../.git/config",
        "missing.py",
        "a\0b",
        "x" * 300,
        5,
    ],
)
@pytest.mark.parametrize("tool", ["read_file", "list_files", "search_code"])
def test_bad_paths_come_back_as_errors(run, tool, path):
    extra = {"pattern": "."} if tool == "search_code" else {}
    out = run(tool, path=path, **extra)
    assert out.startswith("error: ")
    assert "TOP_SECRET" not in out


@pytest.mark.parametrize("target", ["../outside.txt", ".git/config"])
def test_symlinks_do_not_leak(run, repo, target):
    (repo / "link.txt").symlink_to(target)
    assert run("read_file", path="link.txt").startswith("error: ")
    assert run("search_code", pattern="TOP_SECRET") == "no matches"
    assert run("search_code", pattern="TOP_SECRET", path="link.txt").startswith("error: ")


def test_symlink_loop_is_an_error(run, repo):
    (repo / "loop").symlink_to("loop")
    assert run("read_file", path="loop").startswith("error: ")


@pytest.mark.parametrize("path", ["--all", "..", "a\0b"])
def test_recent_commits_rejects_bad_paths(run, path):
    assert run("recent_commits", path=path).startswith("error: ")


@pytest.mark.parametrize(
    ("name", "arguments", "message"),
    [
        ("rm_rf", "{}", "unknown tool"),
        ("read_file", '{"path": ', "not valid JSON"),
        ("read_file", "[1]", "must be a JSON object"),
        ("read_file", "{}", "bad arguments"),
        ("read_file", '{"file": "a.py"}', "bad arguments"),
        ("search_code", '{"pattern": "("}', "invalid regex"),
    ],
)
def test_bad_calls_come_back_as_errors(repo, name, arguments, message):
    out = Registry(fs_tools(Workspace(repo))).run(name, arguments, 8_000)
    assert out.startswith("error: ")
    assert message in out


def test_registry_rejects_duplicate_names():
    tool = Tool("t", "", {}, str)
    with pytest.raises(ValueError, match="duplicate"):
        Registry([tool, tool])


def test_truncate_keeps_head_and_tail():
    assert truncate("short", 10) == "short"
    out = truncate("a" * 50 + "b" * 50, 20)
    assert out.startswith("a" * 10 + "\n")
    assert out.endswith("\n" + "b" * 10)
    assert "80 chars truncated" in out


def test_tracer_appends_json_lines(tmp_path):
    path = tmp_path / "runs" / "1.jsonl"
    for step in (1, 2):
        tracer = Tracer(path)
        tracer.log("llm", step=step)
        tracer.close()
    records = [json.loads(line) for line in path.read_text().splitlines()]
    assert [(r["kind"], r["step"]) for r in records] == [("llm", 1), ("llm", 2)]
