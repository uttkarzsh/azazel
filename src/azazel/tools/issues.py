import re
import unicodedata
from typing import Any, Protocol

import httpx

from azazel.tools.registry import Tool, ToolError


class IssueSource(Protocol):
    def search_issues(self, query: str) -> list[dict[str, Any]]: ...
    def get_issue(self, number: int) -> dict[str, Any]: ...


def _words(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9]+", folded)


class LocalIssues:
    """IssueSource for evals. Searches like GitHub does, so evals hit the same problems.

    Every word of the query must match, so a longer query finds less. An issue word also
    matches without its ending ("numerals" is found by "numeral", not the other way round),
    and "to_roman" has to match as a phrase.
    """

    def __init__(self, issues: list[dict[str, Any]]) -> None:
        self.issues = {i["number"]: i for i in issues}
        self._text = {
            n: [{w, re.sub(r"(s|ed|ing|ly)$", "", w)} for w in _words(f"{i['title']} {i['body']}")]
            for n, i in self.issues.items()
        }

    def search_issues(self, query: str) -> list[dict[str, Any]]:
        phrases = [_words(part) for part in query.split()]
        return [
            self.issues[n]
            for n, text in self._text.items()
            if all(self._has(text, phrase) for phrase in phrases)
        ]

    def get_issue(self, number: int) -> dict[str, Any]:
        return self.issues[number]

    @staticmethod
    def _has(text: list[set[str]], phrase: list[str]) -> bool:
        return any(
            all(word in forms for word, forms in zip(phrase, text[start:], strict=False))
            for start in range(len(text) - len(phrase) + 1)
        )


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
