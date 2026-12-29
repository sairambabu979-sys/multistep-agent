"""The API's audit log: every change it makes and every request it refuses.

One JSON line per entry in ``<state dir>/audit.jsonl``, appended and fsynced before the
response is sent: who (the token's person, or ``anonymous``), their role, what they asked,
for which run, whether it was done, and why not. Reads are not logged: a dashboard that
polls would bury the changes. Tokens never appear in it.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from msa.lines import split_lines


@dataclass(frozen=True, slots=True)
class Entry:
    principal: str
    role: str
    action: str
    run: str | None
    status: int
    detail: str = ""
    at: str = ""


class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = path

    def record(self, entry: Entry) -> None:
        stamped = asdict(entry) | {"at": datetime.now(UTC).isoformat(timespec="milliseconds")}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = (json.dumps(stamped, sort_keys=True) + "\n").encode()
        with self.path.open("a+b") as handle:
            if handle.seek(0, os.SEEK_END) > 0:  # do not run on from a line a crash left torn
                handle.seek(-1, os.SEEK_END)
                if handle.read(1) != b"\n":
                    line = b"\n" + line
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())

    def entries(self, *, limit: int = 500) -> list[dict[str, Any]]:
        """The last ``limit`` entries, oldest first. A line that is not an entry (torn by a
        crash, or damaged) is reported in its place, never hidden: this is an audit log."""
        if not self.path.exists():
            return []
        text = self.path.read_text(encoding="utf-8", errors="replace")
        numbered = [(n, line) for n, line in enumerate(split_lines(text), 1) if line.strip()]
        return [_entry(n, line) for n, line in numbered[-limit:]]


def _entry(number: int, line: str) -> dict[str, Any]:
    try:
        found = json.loads(line)
    except ValueError:
        found = None
    if isinstance(found, dict) and found.keys() >= {f.name for f in fields(Entry)}:
        return found
    detail = f"line {number} of the audit log is not a valid entry"
    return asdict(Entry("unknown", "-", "unreadable entry", None, 0, detail))
