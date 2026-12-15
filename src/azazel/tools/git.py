import subprocess
from pathlib import Path

from azazel.tools.registry import Tool, ToolError


def git_tools(repo: Path) -> list[Tool]:
    def recent_commits(path: str = "", limit: int = 10) -> str:
        if path.startswith("-"):
            raise ToolError("path must be a file or directory, not an option")
        cmd = [
            "git",
            "-C",
            str(repo),
            "log",
            f"-n{max(1, min(limit, 30))}",
            "--date=short",
            "--format=%h %ad %an: %s",
        ]
        if path:
            cmd += ["--", path]
        try:
            # fixed command, no shell, and path can only follow "--"
            p = subprocess.run(  # noqa: S603
                cmd, capture_output=True, text=True, errors="replace", timeout=20
            )
        except subprocess.TimeoutExpired as e:
            raise ToolError("git log timed out") from e
        if p.returncode != 0:
            raise ToolError(p.stderr.strip()[:500])
        return p.stdout.strip() or "no commits"

    return [
        Tool(
            "recent_commits",
            "Recent commits, optionally only those touching a path. Useful to spot regressions.",
            {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 30},
                },
            },
            recent_commits,
        )
    ]
