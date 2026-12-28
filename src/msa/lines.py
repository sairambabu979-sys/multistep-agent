"""Lines as git, ripgrep, ruff and JSON Lines count them: a newline ends one, nothing else.

``str.splitlines`` also breaks at form feeds, lone carriage returns, U+0085, U+2028 and
others. Used on a diff, it cuts an added line in two and loses the second half; on a JSON
Lines file, it loses the record; on a source file, it numbers the lines differently from
every tool that reports on them.
"""

from __future__ import annotations


def split_lines(text: str, *, keepends: bool = False) -> list[str]:
    """The lines of ``text``. Without ``keepends``, a ``\\r\\n`` ending is dropped whole."""
    lines = text.split("\n")
    last = lines.pop()  # what follows the final newline: no line at all when empty
    if keepends:
        return [f"{line}\n" for line in lines] + ([last] if last else [])
    return [line.removesuffix("\r") for line in (*lines, *([last] if last else []))]
