from typing import Any, Protocol

import httpx

from azazel.tools.registry import Tool, ToolError


class IssueSource(Protocol):
    def search_issues(self, query: str) -> list[dict[str, Any]]: ...
    def get_issue(self, number: int) -> dict[str, Any]: ...


class LocalIssues:
    """IssueSource for evals: naive keyword search over the issue files."""

    def __init__(self, issues: list[dict[str, Any]]) -> None:
        self.issues = {i["number"]: i for i in issues}

    def search_issues(self, query: str) -> list[dict[str, Any]]:
        words = {w for w in query.lower().split() if len(w) > 2}
        scored = [
            (sum(w in f"{i['title']} {i['body']}".lower() for w in words), i)
            for i in self.issues.values()
        ]
        return [i for s, i in sorted(scored, key=lambda x: -x[0]) if s > 0]

    def get_issue(self, number: int) -> dict[str, Any]:
        return self.issues[number]


def issue_tools(src: IssueSource, current: int) -> list[Tool]:
    def search_issues(query: str) -> str:
        try:
            found = src.search_issues(query)
        except httpx.HTTPError as e:
            raise ToolError(f"issue search failed: {e}") from e
        items = [i for i in found if i["number"] != current]
        lines = [f"#{i['number']} [{i['state']}] {i['title']}" for i in items[:15]]
        return "\n".join(lines) or "no matching issues"

    def get_issue(number: int) -> str:
        if type(number) is not int:  # it ends up in a URL, so "1/../.." must not get through
            raise ToolError("number must be an integer")
        try:
            i = src.get_issue(number)
        except KeyError:
            raise ToolError(f"issue #{number} not found") from None
        except httpx.HTTPError as e:
            raise ToolError(f"could not read issue #{number}: {e}") from e
        return f"#{i['number']} [{i['state']}] {i['title']}\n\n{(i.get('body') or '')[:4000]}"

    obj = {"type": "object"}
    return [
        Tool(
            "search_issues",
            "Search this repository's issues by keywords (not regex). Use it to find duplicates.",
            {**obj, "properties": {"query": {"type": "string"}}, "required": ["query"]},
            search_issues,
        ),
        Tool(
            "get_issue",
            "Read one issue's title and body by number.",
            {**obj, "properties": {"number": {"type": "integer"}}, "required": ["number"]},
            get_issue,
        ),
    ]
