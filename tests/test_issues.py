import json

import httpx
import pytest

from azazel.tools.issues import LocalIssues, issue_tools
from azazel.tools.registry import Registry

ISSUES = [
    {"number": 1, "state": "open", "title": "Roman numerals look wrong", "body": "4 gives IIII"},
    {"number": 2, "state": "closed", "title": "Slugs lose accents", "body": None},
    {"number": 6, "state": "open", "title": "9 is wrong", "body": "roman numerals again"},
]


def runner(source, current=6):
    registry = Registry(issue_tools(source, current))
    return lambda name, **args: registry.run(name, json.dumps(args), 8_000)


def test_search_finds_other_issues_best_match_first():
    run = runner(LocalIssues(ISSUES), current=2)
    out = run("search_issues", query="roman numerals look")
    assert out == "#1 [open] Roman numerals look wrong\n#6 [open] 9 is wrong"


def test_search_leaves_out_the_current_issue():
    run = runner(LocalIssues(ISSUES), current=6)
    assert run("search_issues", query="roman") == "#1 [open] Roman numerals look wrong"
    assert run("search_issues", query="kubernetes") == "no matching issues"


def test_get_issue():
    run = runner(LocalIssues(ISSUES))
    assert run("get_issue", number=1) == "#1 [open] Roman numerals look wrong\n\n4 gives IIII"
    assert run("get_issue", number=2) == "#2 [closed] Slugs lose accents\n\n"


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
