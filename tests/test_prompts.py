import pytest

from azazel.agent.prompts import parse_labels, triage_task, trim_preamble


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


@pytest.mark.parametrize(
    "heading", ["## Summary", "## **Summary**", "**Summary**", "**Summary:**", "**Summary**:"]
)
def test_preamble_is_trimmed(heading):
    assert trim_preamble(f"Let me summarize.\n\n{heading} x") == f"{heading} x"


def test_no_summary_section_keeps_everything():
    assert trim_preamble("In summary, it breaks.") == "In summary, it breaks."
