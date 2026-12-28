"""The service's own files, damaged: the audit log and the tokens."""

from __future__ import annotations

from pathlib import Path

import pytest

from msa.service.audit import AuditLog, Entry
from msa.service.tokens import Role, TokenError, TokenStore


def entry(action: str) -> Entry:
    return Entry("ana", "admin", action, "r1", 200)


def test_an_entry_after_a_torn_line_is_kept_and_the_torn_one_is_reported(tmp_path: Path) -> None:
    log = AuditLog(tmp_path / "audit.jsonl")
    log.record(entry("start"))
    with log.path.open("ab") as handle:
        handle.write(b'{"action": "appr')  # power lost mid-write
    log.record(entry("cancel"))
    found = log.entries()
    assert [e["action"] for e in found] == ["start", "unreadable entry", "cancel"]
    assert found[1]["detail"] == "line 2 of the audit log is not a valid entry"
    assert [e["action"] for e in log.entries(limit=1)] == ["cancel"]


@pytest.mark.parametrize("damage", [b"\xff\xfe\n", b"[]\n", b"{}\n", b"5\n"])
def test_a_damaged_audit_line_never_hides_the_others(tmp_path: Path, damage: bytes) -> None:
    log = AuditLog(tmp_path / "audit.jsonl")
    log.record(entry("start"))
    with log.path.open("ab") as handle:
        handle.write(damage + b"\n")  # and an empty line, which is nothing
    assert [e["action"] for e in log.entries()] == ["start", "unreadable entry"]


@pytest.mark.parametrize(
    "damage", [b"\xff\xfe", b'[{"name": "a', b"", b"5", b"[5]", b'[{"name": "ana"}]']
)
def test_a_damaged_token_file_is_refused_and_never_overwritten(
    tmp_path: Path, damage: bytes
) -> None:
    store = TokenStore(tmp_path / "tokens.json")
    token = store.issue("ana", Role.ADMIN)
    store.path.write_bytes(damage)
    with pytest.raises(TokenError, match=r"tokens\.json"):
        store.verify(token)
    with pytest.raises(TokenError, match=r"tokens\.json"):
        store.issue("ben", Role.VIEWER)
    assert store.path.read_bytes() == damage
