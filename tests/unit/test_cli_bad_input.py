"""Bad input to ``msa`` is one line on stderr and exit 1 or 2, never a traceback."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from msa import cli
from msa.llm.cassette import CASSETTE_VERSION
from tests.support.scripts import ROOT

runner = CliRunner()
BINARY = b"\xff\xfe\x00\x81"


@pytest.fixture(autouse=True)
def here(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MSA_USER_PREFERENCES", str(tmp_path / "none.yaml"))
    monkeypatch.setenv("MSA_USER_SKILLS", str(tmp_path / "none"))
    for name in ("MSA_DB", "MSA_CONFIG", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "msa.toml").write_bytes((ROOT / "msa.toml").read_bytes())
    (tmp_path / "binary").write_bytes(BINARY)
    (tmp_path / "folder").mkdir()
    return tmp_path


def refused(*args: str) -> str:
    result = runner.invoke(cli.app, args)
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    assert result.exit_code in {1, 2}
    return " ".join(result.output.replace("│", " ").split())


@pytest.mark.parametrize("db", ["binary", "folder", "binary/under/a/file.db"])
@pytest.mark.parametrize("command", [["runs"], ["simulate"], ["resume", "r1"], ["cancel", "r1"]])
def test_a_journal_that_cannot_be_opened(command: list[str], db: str, here: Path) -> None:
    assert f"error: cannot open the journal {db}" in refused(*command, "--db", db)
    assert (here / "binary").read_bytes() == BINARY  # never replaced


@pytest.mark.parametrize(
    "command",
    [
        ["fsm", "diagram", "--output", "folder"],
        ["config", "schema", "--output", "folder"],
        ["prefs", "export", "--output", "folder"],
        ["prefs", "export", "--output", "binary/x"],
    ],
)
def test_output_that_cannot_be_written(command: list[str]) -> None:
    assert "cannot be written" in refused(*command)


@pytest.mark.parametrize("command", [["run", "--task-file", "binary"], ["skills", "add", "binary"]])
def test_input_that_is_not_text(command: list[str]) -> None:
    assert "error: binary is not UTF-8 text" in refused(*command)


@pytest.mark.parametrize("content", [BINARY, b"[]", b"{}", b'{"version": 1}', b"{"])
def test_a_replay_file_that_is_not_a_cassette(content: bytes, here: Path) -> None:
    (here / "cassette.json").write_bytes(content)
    said = refused("run", "--task", "x", "--replay", "cassette.json")
    assert "cassette.json is not a cassette" in said


def test_a_response_store_that_is_not_one(here: Path) -> None:
    (here / ".msa").mkdir()
    (here / ".msa" / "responses.db").write_bytes(b"not a database, whatever its name says")
    cassette = {"version": CASSETTE_VERSION, "interactions": []}
    (here / "cassette.json").write_text(json.dumps(cassette))
    said = refused("run", "--task", "x", "--replay", "cassette.json")
    assert "error: cannot open the response store" in said


@pytest.mark.parametrize("content", [BINARY, b"a = 2024-13-45\n", b"a = "])
def test_settings_that_are_not_toml(content: bytes, here: Path) -> None:
    (here / "msa.toml").write_bytes(content)
    assert "error: msa.toml: invalid TOML" in refused("config", "check")
    assert "error: msa.toml: invalid TOML" in refused("runs")


def test_settings_that_are_a_directory() -> None:
    assert "error: folder cannot be read" in refused("--config", "folder", "config", "check")


@pytest.mark.parametrize("content", [BINARY, b"a: 2024-13-45\n", b"a: ["])
def test_preferences_policy_and_skills_that_are_not_yaml(content: bytes, here: Path) -> None:
    (here / ".msa" / "skills" / "x").mkdir(parents=True)
    for name in ("preferences.yaml", "policy.yaml", "skills/x/1.yaml"):
        (here / ".msa" / name).write_bytes(content)
        command = ["skills", "list"] if name.startswith("skills") else ["prefs", "list"]
        assert "not valid YAML" in refused(*command)
        (here / ".msa" / name).unlink()


@pytest.mark.parametrize("amount", ["inf", "nan", "1e308", "-1"])
@pytest.mark.parametrize(
    "command",
    [
        ["simulate", "--budget-usd"],
        ["run", "--task", "x", "--budget-usd"],
        ["eval", "run", "--max-total-usd"],  # nan would have meant no limit at all
    ],
)
def test_amounts_that_are_not_amounts(command: list[str], amount: str) -> None:
    assert "Invalid value" in refused(*command, amount)


@pytest.mark.parametrize("content", [BINARY, b"{", b"5"])
def test_a_damaged_token_file(content: bytes, here: Path) -> None:
    (here / ".msa").mkdir()
    (here / ".msa" / "tokens.json").write_bytes(content)
    for command in (["list"], ["add", "ana"], ["revoke", "ana"]):
        assert "tokens.json" in refused("tokens", *command)
    assert (here / ".msa" / "tokens.json").read_bytes() == content


def test_eval_results_that_cannot_be_read(here: Path) -> None:
    assert "cannot be read" in refused("eval", "report", "a" * 3000)
    (here / "folder" / "results.jsonl").write_text(json.dumps({"task": "x"}) + "\n")
    said = refused("eval", "report", "folder")
    assert "results.jsonl, line 1, is not a result" in said
