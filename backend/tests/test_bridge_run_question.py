"""bridge.run.parse_question: the question protocol at the end of an agent's turn."""

from __future__ import annotations

import pytest

from bridge.run import QUESTION_PROTOCOL, parse_question


def test_question_with_options():
    text = (
        "I looked at the schema.\nQUESTION: Which database should I use?\nOPTIONS: sqlite | postgres | duckdb"
    )
    assert parse_question(text) == ("Which database should I use?", ["sqlite", "postgres", "duckdb"])


def test_question_without_options():
    assert parse_question("All set up.\n\nQUESTION: Should I also add a migration?") == (
        "Should I also add a migration?",
        [],
    )


def test_extra_whitespace_and_blank_lines_are_ignored():
    text = "Done reading.\n\n   QUESTION:    Ship it now?   \n  OPTIONS:  yes |  no  | | later  \n\n\n"
    assert parse_question(text) == ("Ship it now?", ["yes", "no", "later"])


@pytest.mark.parametrize(
    "text",
    [
        "question: Keep the old API?\noptions: keep | drop",
        "Question: Keep the old API?\nOptions: keep | drop",
        "**QUESTION:** Keep the old API?\n**OPTIONS:** keep | drop",
    ],
)
def test_case_and_markdown_variants(text):
    assert parse_question(text) == ("Keep the old API?", ["keep", "drop"])


def test_multi_line_text_before_the_question():
    text = "Line one.\n\n- a bullet\n- another\n\nQUESTION: Proceed with plan B?\nOPTIONS: yes | no"
    assert parse_question(text) == ("Proceed with plan B?", ["yes", "no"])


@pytest.mark.parametrize(
    "text",
    [
        "QUESTION: Which one?\nOPTIONS: a | b\nI went ahead with a anyway.",  # not at the end
        "QUESTION: Which one?\nThen I did it.",
        "All done, tests pass.",
        "OPTIONS: a | b",  # options without a question
        "QUESTION:   \nOPTIONS: a | b",  # empty question
        "",
    ],
)
def test_no_question_unless_it_ends_the_turn(text):
    assert parse_question(text) is None


def test_the_protocol_text_documents_the_format_parse_question_reads():
    assert "QUESTION: <" in QUESTION_PROTOCOL
    assert "OPTIONS: " in QUESTION_PROTOCOL


@pytest.mark.parametrize(
    "text",
    [
        "```\nQUESTION: Which one?\nOPTIONS: a | b\n```",
        "```text\nQUESTION: Which one?\nOPTIONS: a | b\n```\n\nI'll wait for your answer.",
        "QUESTION: Which one?\nOPTIONS: a | b\nLet me know which you prefer.",
        "QUESTION: Which one?\nOPTIONS: a | b\nWaiting for input.",
        "QUESTION: Which one?\nOPTIONS: a | b\nI'll wait for the reviewer.",
        "QUESTION: Which one?\nOPTIONS: a | b\nI\u2019ll wait for your choice.",
    ],
)
def test_code_fences_and_a_waiting_remark_are_ignored(text):
    assert parse_question(text) == ("Which one?", ["a", "b"])


@pytest.mark.parametrize(
    "text",
    [
        "Here is the format:\n```\nQUESTION: <one-line question>\nOPTIONS: a | b\n```",
        "QUESTION: Which one?\nOPTIONS: a | b\nI am now refactoring the parser, waiting on tests.",
        "QUESTION: Which one?\nOPTIONS: a | b\nWaiting for CI, then I merge.",
    ],
)
def test_a_quoted_protocol_or_ongoing_work_is_not_a_question(text):
    assert parse_question(text) is None
