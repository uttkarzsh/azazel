import time
from pathlib import Path

import regex

from azazel.tools.registry import Tool, ToolError

SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", "node_modules", ".pytest_cache", ".ruff_cache"}
MAX_LISTED = 500
MAX_MATCHES = 100
SEARCH_TIMEOUT_S = 5.0  # for a whole search_code call


class Workspace:
    """All file access goes through here, so the agent can never leave the repo."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def resolve(self, rel: str) -> Path:
        try:
            p = (self.root / rel).resolve()  # follows symlinks, so links can't escape either
        except RuntimeError as e:
            raise ToolError(f"path {rel!r} is a symlink loop") from e
        if not p.is_relative_to(self.root):
            raise ToolError(f"path {rel!r} is outside the repository")
        # lower(): on macOS and Windows, .GIT/config opens .git/config
        if ".git" in (part.lower() for part in p.relative_to(self.root).parts):
            raise ToolError("the .git directory is off limits")
        return p

    def rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix()

    def walk(self, base: Path):
        for p in sorted(base.rglob("*")):
            if any(part in SKIP_DIRS for part in p.relative_to(self.root).parts):
                continue
            if p.is_file() and not p.is_symlink():  # a link could point at .git or outside the repo
                yield p


def fs_tools(ws: Workspace) -> list[Tool]:
    def list_files(path: str = ".") -> str:
        base = ws.resolve(path)
        if not base.is_dir():
            raise ToolError(f"{path!r} is not a directory")
        files = [ws.rel(p) for p in ws.walk(base)]
        more = f"\n... and {len(files) - MAX_LISTED} more" if len(files) > MAX_LISTED else ""
        return "\n".join(files[:MAX_LISTED]) + more if files else "(no files)"

    def read_file(path: str, start_line: int = 1, end_line: int | None = None) -> str:
        p = ws.resolve(path)
        if not p.is_file():
            raise ToolError(f"{path!r} does not exist. Use list_files to see what exists.")
        lines = p.read_text(errors="replace").splitlines()
        end = min(end_line or len(lines), len(lines))
        if start_line < 1 or start_line > max(end, 1):
            raise ToolError(f"bad line range {start_line}-{end_line}; file has {len(lines)} lines")
        body = "\n".join(
            f"{i:>5} | {line}" for i, line in enumerate(lines[start_line - 1 : end], start_line)
        )
        return f"{path} (lines {start_line}-{end} of {len(lines)})\n{body}"

    def search_code(pattern: str, path: str = ".") -> str:
        try:
            rx = regex.compile(pattern)
        except regex.error as e:
            raise ToolError(f"invalid regex: {e}") from e
        base = ws.resolve(path)
        if not base.exists():
            raise ToolError(f"{path!r} does not exist. Use list_files to see what exists.")
        deadline = time.monotonic() + SEARCH_TIMEOUT_S
        hits: list[str] = []
        for p in [base] if base.is_file() else ws.walk(base):
            try:
                text = p.read_text()
            except (UnicodeDecodeError, OSError):
                continue  # skip binaries
            for n, line in enumerate(text.splitlines(), 1):
                # a pattern like (a+)+$ can take forever, and the issue text can ask for one
                try:
                    left = max(deadline - time.monotonic(), 0.001)
                    found = rx.search(line, timeout=left)  # pyright: ignore[reportUnknownMemberType]
                except TimeoutError as e:
                    raise ToolError("search took too long; use a simpler pattern") from e
                if found:
                    hits.append(f"{ws.rel(p)}:{n}: {line.strip()[:200]}")
                    if len(hits) >= MAX_MATCHES:
                        return "\n".join(hits) + "\n(stopped at 100 matches; narrow the pattern)"
        return "\n".join(hits) or "no matches"

    obj = {"type": "object"}
    return [
        Tool(
            "list_files",
            "List files in the repository (recursively), relative to the repo root.",
            {
                **obj,
                "properties": {"path": {"type": "string", "description": "Directory, default '.'"}},
            },
            list_files,
        ),
        Tool(
            "read_file",
            "Read a text file with line numbers. Use start_line/end_line for large files.",
            {
                **obj,
                "properties": {
                    "path": {"type": "string"},
                    "start_line": {"type": "integer", "minimum": 1},
                    "end_line": {"type": "integer", "minimum": 1},
                },
                "required": ["path"],
            },
            read_file,
        ),
        Tool(
            "search_code",
            "Search file contents with a Python regex. Returns file:line: text for each match.",
            {
                **obj,
                "properties": {"pattern": {"type": "string"}, "path": {"type": "string"}},
                "required": ["pattern"],
            },
            search_code,
        ),
    ]
