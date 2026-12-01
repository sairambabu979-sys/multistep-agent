"""pip-audit runs wherever msa does (ADR-020): it is a runtime dependency, found by msa's own
interpreter when no ``pip-audit`` command is on PATH."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from msa.runtime.security import audit_argv


def test_pip_audit_on_path_is_used_as_configured(tmp_path: Path) -> None:
    script = tmp_path / "pip-audit"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    assert audit_argv(("pip-audit", "--strict"), str(tmp_path)) == ["pip-audit", "--strict"]


def test_without_pip_audit_on_path_the_one_installed_with_msa_runs(tmp_path: Path) -> None:
    """As after ``uv tool install``: only msa's own command is on PATH."""
    assert audit_argv(("pip-audit", "--strict"), str(tmp_path)) == [
        sys.executable,
        "-m",
        "pip_audit",
        "--strict",
    ]
    version = subprocess.run(
        [*audit_argv(("pip-audit",), str(tmp_path)), "--version"],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    assert version.stdout.startswith("pip-audit ")  # it runs, offline


def test_another_audit_command_is_left_as_it_is(tmp_path: Path) -> None:
    assert audit_argv(("/opt/audit/pip-audit",), str(tmp_path)) == ["/opt/audit/pip-audit"]
    assert audit_argv((), str(tmp_path)) == []
