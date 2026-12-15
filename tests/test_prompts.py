import pytest

from azazel.agent.prompts import parse_labels, triage_task


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("LABELS: bug", ["bug"]),
        ("LABELS: bug, duplicate", ["bug", "duplicate"]),
        ("`LABELS: bug`", ["bug"]),
        ("**LABELS:** `Bug`, Needs-Info", ["bug", "needs-info"]),
        ("labels: BUG, bug", ["bug"]),
        ("LABELS: wontfix, security, bug", ["bug"]),
        ("LABELS:", []),
    ],
)
def test_labels_line_is_parsed_and_removed(line, expected):
    assert parse_labels(f"**Summary** It breaks.\n\n{line}\n") == (
        "**Summary** It breaks.",
        expected,
    )


def test_no_labels_line():
    assert parse_labels("Just text.") == ("Just text.", [])


def test_triage_task_fences_the_issue():
    task = triage_task("A title", "A body", 7)
    assert "#7" in task
    assert "<issue>\n<title>A title</title>\n<body>\nA body\n</body>\n</issue>" in task
