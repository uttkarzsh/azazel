import json

import httpx
import pytest

from azazel.tools.issues import LocalIssues, issue_tools
from azazel.tools.registry import Registry

ISSUES = [
    {
        "number": 1,
        "state": "open",
        "title": "Roman numerals look wrong",
        "body": "to_roman(4) gives IIII",
    },
    {"number": 2, "state": "closed", "title": "Café loses its accent", "body": None},
    {"number": 6, "state": "open", "title": "9 is wrong", "body": "roman numerals up to 40"},
]


def runner(source, current=6):
    registry = Registry(issue_tools(source, current))
    return lambda name, **args: registry.run(name, json.dumps(args), 8_000)


@pytest.mark.parametrize(
    ("query", "found"),
    [
        ("roman", [1, 6]),
        ("ROMAN numeral", [1, 6]),  # endings in the issue text are ignored...
        ("romans", []),  # ...but not the ones in the query
        ("roman numerals gives", [1]),  # every word must match
        ("roman numerals gives kubernetes", []),
        ("to_roman", [1]),  # a phrase: #6 has "to" and "roman", but not together
        ("cafe", [2]),
    ],
)
def test_local_search_behaves_like_github(query, found):
    assert [i["number"] for i in LocalIssues(ISSUES).search_issues(query)] == found


def test_search_leaves_out_the_current_issue():
    run = runner(LocalIssues(ISSUES), current=6)
    assert run("search_issues", query="roman") == "#1 [open] Roman numerals look wrong"
    assert run("search_issues", query="kubernetes") == "no matching issues"


def test_get_issue():
    run = runner(LocalIssues(ISSUES))
    assert (
        run("get_issue", number=1)
        == "#1 [open] Roman numerals look wrong\n\nto_roman(4) gives IIII"
    )
    assert run("get_issue", number=2) == "#2 [closed] Café loses its accent\n\n"


@pytest.mark.parametrize("number", [99, "1", "1/../../../user", None, True])
def test_bad_issue_numbers_are_errors(number):
    assert runner(LocalIssues(ISSUES))("get_issue", number=number).startswith("error: ")


def test_github_errors_reach_the_model_as_text():
    class Down:
        def search_issues(self, query):
            raise httpx.ConnectError("no network")

        get_issue = search_issues

    run = runner(Down())
    assert run("search_issues", query="x") == "error: issue search failed: no network"
    assert run("get_issue", number=1).startswith("error: could not read issue #1")
