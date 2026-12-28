"""msa.lines: a newline ends a line, and no other character does."""

from __future__ import annotations

import pytest

from msa.lines import split_lines

# What str.splitlines breaks at, beyond \n and \r\n.
OTHERS = ("\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")


@pytest.mark.parametrize("other", OTHERS)
def test_only_a_newline_ends_a_line(other: str) -> None:
    text = f"a{other}b\nc\n"
    assert len(text.splitlines()) == 3  # the behaviour this module exists to avoid
    assert split_lines(text) == [f"a{other}b", "c"]
    assert split_lines(text, keepends=True) == [f"a{other}b\n", "c\n"]


@pytest.mark.parametrize("text", ["", "a", "a\n", "a\nb", "\n", "\n\n", "a\r\nb\r\n", "a\r\nb"])
def test_ordinary_text_splits_as_it_always_did(text: str) -> None:
    assert split_lines(text) == text.splitlines()
    assert split_lines(text, keepends=True) == text.splitlines(keepends=True)
    assert "".join(split_lines(text, keepends=True)) == text
