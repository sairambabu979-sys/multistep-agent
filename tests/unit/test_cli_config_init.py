"""``msa config init``: an installed ``msa`` can make its own settings file.

Before it, ``msa run`` from a package install stopped at "needs msa.toml" with no way to
get one short of copying it from a clone.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from msa import cli
from msa.cli import configuration
from msa.cli.configuration import starter
from msa.config import load_config
from msa.runtime.verify import check_argv
from tests.support.scripts import ROOT

runner = CliRunner()


def test_the_starter_is_the_committed_msa_toml_without_its_schema_line() -> None:
    committed = (ROOT / "msa.toml").read_text(encoding="utf-8")
    first, rest = committed.split("\n", 1)
    assert first.startswith("#:schema ")  # an editor hint that points into the repository
    assert starter() == rest, "src/msa/starter.toml is stale. Regenerate it with: make docs"


def test_init_writes_a_valid_starter(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(cli.app, ["config", "init"])
    assert result.exit_code == 0, result.output
    assert result.output.startswith("wrote msa.toml")
    written = tmp_path / "msa.toml"
    assert written.read_text(encoding="utf-8") == starter()
    load_config(written)  # valid
    checked = runner.invoke(cli.app, ["config", "check"])
    assert checked.exit_code == 0, checked.output


def test_init_writes_where_config_points(tmp_path: Path) -> None:
    target = tmp_path / "settings" / "agent.toml"
    result = runner.invoke(cli.app, ["--config", str(target), "config", "init"])
    assert result.exit_code == 0, result.output
    assert target.read_text(encoding="utf-8") == starter()


def test_init_never_overwrites_without_force(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "msa.toml").write_text("# mine\n", encoding="utf-8")
    refused = runner.invoke(cli.app, ["config", "init"])
    assert refused.exit_code == 1
    assert "already exists" in refused.output
    assert (tmp_path / "msa.toml").read_text(encoding="utf-8") == "# mine\n"
    forced = runner.invoke(cli.app, ["config", "init", "--force"])
    assert forced.exit_code == 0, forced.output
    assert (tmp_path / "msa.toml").read_text(encoding="utf-8") == starter()


def test_a_command_that_needs_settings_says_how_to_get_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)  # no msa.toml here
    result = runner.invoke(cli.app, ["llm", "ping"])
    assert result.exit_code == 1
    assert "msa config init" in result.output


# ---------- fitting the starter to a repository (--repo)


def _repo_with_venv(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    python = repo / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("", encoding="utf-8")
    return repo


def _fake_checks(
    monkeypatch: pytest.MonkeyPatch, *, missing: set[str], failing: set[str]
) -> list[list[str]]:
    """Every probe ``fit`` makes, answered without running anything: ``--version`` fails
    for a module in ``missing``; a check fails when its name is in ``failing``."""
    calls: list[list[str]] = []

    def run(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        module = args[2]
        if args[3:] == ["--version"]:
            code = 1 if module in missing else 0
        else:
            code = 1 if any(args[2:] == check_argv(c, ()) for c in failing) else 0  # type: ignore[arg-type]
        return subprocess.CompletedProcess(args, code, "", "")

    monkeypatch.setattr(configuration, "_run", run)
    monkeypatch.setattr(configuration, "_committed_tree", lambda repo, into: True)
    return calls


def _setting(text: str, key: str) -> str:
    (line,) = [line for line in text.splitlines() if line.startswith(f"{key} = ")][:1]
    return line


def test_fit_uses_the_repositorys_venv_and_only_the_checks_it_passes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _repo_with_venv(tmp_path)
    _fake_checks(monkeypatch, missing=set(), failing={"mypy"})
    fitted = configuration.fit(starter(), repo)
    python = repo.resolve() / ".venv" / "bin" / "python"
    assert _setting(fitted.text, "launcher") == f'launcher = ["{python}", "-m"]'
    assert _setting(fitted.text, "commands") == 'commands = ["ruff_check", "ruff_format_check"]'
    assert any(note.startswith("mypy: off (the committed tree fails it") for note in fitted.notes)
    # Only the first launcher (the local sandbox's) changes; the container's stays.
    assert 'launcher = ["python", "-m"]' in fitted.text


def test_fit_leaves_off_a_check_whose_tool_is_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _repo_with_venv(tmp_path)
    calls = _fake_checks(monkeypatch, missing={"mypy", "pytest"}, failing=set())
    fitted = configuration.fit(starter(), repo)
    assert _setting(fitted.text, "commands") == 'commands = ["ruff_check", "ruff_format_check"]'
    assert "mypy: off (mypy is not installed there)" in fitted.notes
    assert any("pytest is not installed" in note for note in fitted.notes)
    assert not any(call[2] == "mypy" and call[3:] != ["--version"] for call in calls)


def test_each_check_is_probed_with_the_command_line_a_run_uses(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``python -m mypy`` with no target fails whatever the code; a run checks ``.``."""
    repo = _repo_with_venv(tmp_path)
    calls = _fake_checks(monkeypatch, missing=set(), failing=set())
    configuration.fit(starter(), repo)
    probes = [call[2:] for call in calls if call[3:] != ["--version"]]
    assert probes == [check_argv(command, ()) for command, _ in configuration.GATES]
    assert ["mypy", "."] in probes


def test_fit_says_ruff_is_needed_even_with_its_checks_off(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The built-in coding preferences run ruff on every changed Python file, whatever
    [verify].commands holds, so a run without it stops at static analysis."""
    repo = _repo_with_venv(tmp_path)
    _fake_checks(monkeypatch, missing={"ruff"}, failing=set())
    fitted = configuration.fit(starter(), repo)
    assert _setting(fitted.text, "commands") == 'commands = ["mypy"]'
    assert any(note.startswith("ruff is not installed there") for note in fitted.notes)


def test_fit_without_a_venv_changes_nothing_and_says_why(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    fitted = configuration.fit(starter(), repo)
    assert fitted.text == starter()
    (note,) = fitted.notes
    assert note.startswith("no .venv in ")


def test_the_fitted_file_is_valid(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo = _repo_with_venv(tmp_path)
    _fake_checks(monkeypatch, missing=set(), failing={"ruff_check", "mypy"})
    target = tmp_path / "msa.toml"
    args = ["--config", str(target), "config", "init", "--repo", str(repo)]
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    settings = load_config(target)
    assert settings.verify.commands == ("ruff_format_check",)


def test_the_committed_tree_is_what_gets_checked(tmp_path: Path) -> None:
    """The checks run on HEAD's files, not the working copy, and nothing is written into it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=u", "-c", "user.email=u@example.invalid"]
    subprocess.run([*git, "init", "-q"], check=True)
    (repo / "kept.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run([*git, "add", "kept.py"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
    (repo / "uncommitted.py").write_text("y = 2\n", encoding="utf-8")
    into = tmp_path / "base"
    into.mkdir()
    assert configuration._committed_tree(repo, into)
    assert sorted(p.name for p in into.iterdir()) == ["kept.py"]
