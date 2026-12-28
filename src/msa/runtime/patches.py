"""Reading ``git diff``: which lines a change touches, and what it adds.

The security review, the release's secret scan and the review's scope rule all stand on
this, so it takes nothing in the diff's content for structure. A hunk is read by the line
counts in its header: an added line whose text is ``++ /dev/null`` prints as
``+++ /dev/null``, and is still content. Lines end at newlines only (``msa.lines``).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from msa.lines import split_lines

_HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_ESCAPE = re.compile(r"\\([0-7]{3}|.)")
_ESCAPED = {"a": "\a", "b": "\b", "t": "\t", "n": "\n", "v": "\v", "f": "\f", "r": "\r"}


@dataclass(frozen=True, slots=True)
class Hunk:
    path: str | None  # the new side's file; None when the change deletes it
    start: int  # its first line on the new side; for a pure deletion, the line it follows
    count: int  # how many lines the new side has
    added: tuple[tuple[int, str], ...]  # (new-side number, text)


def _unquote(match: re.Match[str]) -> str:
    code = match[1]
    return chr(int(code, 8)) if len(code) == 3 else _ESCAPED.get(code, code)


def _new_path(header: str) -> str | None:
    """The file a ``+++`` header names. Git C-quotes a name holding a quote, a backslash or
    a control character, and ends one holding a space with a tab."""
    if header.startswith('"') and header.endswith('"'):
        name = _ESCAPE.sub(_unquote, header[1:-1])
    else:
        name = header.removesuffix("\t")
    return name[2:] if name.startswith("b/") else None  # /dev/null: deleted


def hunks(diff: str) -> Iterator[Hunk]:
    """Every hunk of a ``git diff`` patch, in order."""
    path: str | None = None
    lines = iter(split_lines(diff))
    for line in lines:
        if line.startswith("+++ "):
            path = _new_path(line[4:])
        if not (match := _HUNK.match(line)):
            continue
        old, start, count = int(match[1] or 1), int(match[2]), int(match[3] or 1)
        new, number = count, start
        added: list[tuple[int, str]] = []
        while old > 0 or new > 0:
            content = next(lines, None)
            if content is None:
                break
            if content.startswith("+"):
                # Without NULs, UTF-16 text reads as the characters it holds.
                added.append((number, content[1:].replace("\0", "")))
            if content.startswith(("+", "-")):
                removed = content.startswith("-")
            elif content.startswith("\\"):  # "\ No newline at end of file"
                continue
            else:  # context, on both sides
                removed = False
                old -= 1
            if removed:
                old -= 1
            else:
                new -= 1
                number += 1
        yield Hunk(path, start, count, tuple(added))
