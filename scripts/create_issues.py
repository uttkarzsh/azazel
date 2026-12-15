"""Create the playground issues from evals/tasks in order, so NN-*.toml becomes issue #NN.

usage: uv run python scripts/create_issues.py owner/repo
"""

import subprocess
import sys
import tomllib
from pathlib import Path


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout.strip()


def main() -> None:
    repo = sys.argv[1]
    # Issues and PRs share one counter, so any existing one would shift every number.
    if gh("api", f"repos/{repo}/issues?state=all&per_page=1", "--jq", "length") != "0":
        sys.exit(
            f"{repo} already has issues or PRs, so the numbers would not match. Nothing created."
        )
    for f in sorted(Path("evals/tasks").glob("*.toml")):
        spec = tomllib.loads(f.read_text())
        url = gh(
            "issue", "create", "-R", repo, "--title", spec["title"], "--body", spec["body"].strip()
        )
        print(f.stem, "->", url)
        if int(url.rsplit("/", 1)[1]) != int(f.stem.split("-")[0]):
            sys.exit("issue number does not match the file name, stopping")


if __name__ == "__main__":
    main()
