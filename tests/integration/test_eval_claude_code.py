"""msa.evals.claude_code: arm CC, Claude Code alone, scored by the same hidden tests.

A fake ``claude`` (through ``$MSA_CLAUDE``) stands in for Claude Code: it edits the working
tree as it is told and prints the JSON report ``claude -p --output-format json`` prints. The
copy of the task, the commit of what was left and the hidden-test scoring are real.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest

from msa.config import MsaConfig
from msa.evals import claude_code, corpus, runner
from msa.llm.client import MessagesClient
from msa.runtime.live import LiveEnvironment
from tests.support.llm import config as base_config
from tests.support.scripts import ROOT

pytestmark = pytest.mark.slow

EVALS = ROOT / "evals"
WRAP = "src/textkit/wrap.py"
OLD = "            line = word\n    return lines\n"
GOOD = "            line = word\n    if line:\n        lines.append(line)\n    return lines\n"
WRONG = (
    "            line = word\n    if line and not lines:\n        lines.append(line)\n"
    "    return lines\n"
)
REPORT = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "result": "I kept the last line.",
    "total_cost_usd": 0.42,
    "usage": {
        "input_tokens": 100,
        "cache_creation_input_tokens": 20,
        "cache_read_input_tokens": 300,
        "output_tokens": 50,
    },
}
FAKE = """#!{python}
import json, os, pathlib, sys
mode = os.environ["FAKE_CLAUDE_MODE"]
pathlib.Path(os.environ["FAKE_CLAUDE_ARGS"]).write_text(json.dumps(sys.argv[1:]))
wrap = pathlib.Path("{wrap}")
if mode in ("good", "wrong"):
    new = {good!r} if mode == "good" else {wrong!r}
    wrap.write_text(wrap.read_text().replace({old!r}, new))
report = json.loads({report!r})
if mode in ("hang", "timeout-report"):
    import signal, subprocess, time
    # A child that keeps stdout open and outlives this process unless its group is killed.
    if mode == "hang":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        pathlib.Path(os.environ["FAKE_CLAUDE_ARGS"] + ".child").write_text(str(child.pid))
    else:
        def finish_on_interrupt(*_):
            print(json.dumps(report), flush=True)
            raise SystemExit(130)

        signal.signal(signal.SIGINT, finish_on_interrupt)
    time.sleep(300)
if mode == "garbage":
    print("not json at all")
    sys.exit(1)
if mode == "error":
    report.update(is_error=True, subtype="error_max_budget_usd")
if mode == "api-error":
    report.update(is_error=True, subtype="error", terminal_reason="api_error")
print("some log line")
print(json.dumps(report))
"""


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MsaConfig:
    monkeypatch.setenv("MSA_USER_PREFERENCES", str(tmp_path / "no-user-layer.yaml"))
    config = base_config()
    return config.model_copy(
        update={"sandbox": config.sandbox.model_copy(update={"launcher": (sys.executable, "-m")})}
    )


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    program = tmp_path / "bin" / "claude"
    program.parent.mkdir()
    program.write_text(
        FAKE.format(
            python=sys.executable,
            wrap=WRAP,
            good=GOOD,
            wrong=WRONG,
            old=OLD,
            report=json.dumps(REPORT),
        ),
        encoding="utf-8",
    )
    program.chmod(program.stat().st_mode | stat.S_IXUSR)
    args = tmp_path / "args.json"
    monkeypatch.setenv(claude_code.CLAUDE_ENV, str(program))
    monkeypatch.setenv("FAKE_CLAUDE_ARGS", str(args))
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "nothing")
    return args


def task(name: str) -> corpus.Task:
    (found,) = corpus.load(EVALS, frozenset({name}))
    return found


def run(mode: str, settings: MsaConfig, tmp_path: Path) -> runner.Result:
    os.environ["FAKE_CLAUDE_MODE"] = mode  # the `fake` fixture's monkeypatch restores it
    fields = asyncio.run(
        claude_code.run_claude_code(
            task("textkit-wrap-last-line"), settings, tmp_path / "run", budget_usd=5
        )
    )
    return runner.Result.model_validate(fields)


def test_a_right_change_is_delivered_resolved_and_its_spend_kept(
    settings: MsaConfig, tmp_path: Path, fake: Path
) -> None:
    result = run("good", settings, tmp_path)
    assert result.error is None, result.error
    assert result.arm == "CC"
    assert result.delivered
    assert result.resolved is True
    assert result.hidden_failed == []
    assert result.spend_usd == pytest.approx(0.42)
    assert result.input_tokens == 420
    assert result.output_tokens == 50
    assert result.cache_read_tokens == 300
    assert result.plan_risks == ["I kept the last line."]


def test_claude_code_gets_the_same_model_and_budget_and_runs_alone(
    settings: MsaConfig, tmp_path: Path, fake: Path
) -> None:
    run("good", settings, tmp_path)
    args = json.loads(fake.read_text())
    assert args[args.index("--model") + 1] == settings.models.default
    assert args[args.index("--max-budget-usd") + 1] == "5.00"
    assert "--bare" in args  # nothing of whoever runs it: no CLAUDE.md, hooks or MCP
    assert task("textkit-wrap-last-line").text in args[args.index("-p") + 1]


def test_a_wrong_change_is_delivered_but_not_resolved(
    settings: MsaConfig, tmp_path: Path, fake: Path
) -> None:
    result = run("wrong", settings, tmp_path)
    assert result.delivered
    assert result.resolved is False
    assert any("the_last_line_is_kept" in t for t in result.hidden_failed)


def test_no_change_is_not_delivered_and_says_so(
    settings: MsaConfig, tmp_path: Path, fake: Path
) -> None:
    result = run("nothing", settings, tmp_path)
    assert not result.delivered
    assert result.resolved is False
    assert result.outcome == "claude code changed nothing"


def test_an_error_claude_code_reports_is_kept_with_its_spend(
    settings: MsaConfig, tmp_path: Path, fake: Path
) -> None:
    result = run("error", settings, tmp_path)
    assert result.outcome == "claude code: error_max_budget_usd"
    assert result.spend_usd == pytest.approx(0.42)


def test_an_api_error_claude_code_reports_is_identified_by_its_terminal_reason(
    settings: MsaConfig, tmp_path: Path, fake: Path
) -> None:
    result = run("api-error", settings, tmp_path)
    assert result.outcome == "claude code: api_error"
    assert result.spend_usd == pytest.approx(0.42)


def test_output_that_is_not_json_is_an_error(
    settings: MsaConfig, tmp_path: Path, fake: Path
) -> None:
    result = run("garbage", settings, tmp_path)
    assert result.error is not None
    assert "not json at all" in result.error
    assert not result.delivered


def test_without_claude_code_the_arm_is_refused_before_anything_runs(
    settings: MsaConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(claude_code.CLAUDE_ENV, str(tmp_path / "no-such-claude"))

    def never(_: MsaConfig, __: LiveEnvironment) -> MessagesClient:
        raise AssertionError("no run may start")

    with pytest.raises(runner.ArmUnavailable):
        asyncio.run(
            runner.run_all(
                [task("ledger-statement")], ["B", "CC"], settings, tmp_path, never, budget_usd=5
            )
        )
    assert not (tmp_path / runner.RESULTS).exists()


def test_run_all_runs_arm_cc_and_resumes_without_running_it_twice(
    settings: MsaConfig, tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "good")

    def never(_: MsaConfig, __: LiveEnvironment) -> MessagesClient:
        raise AssertionError("arm CC uses no AEGIS client")

    tasks = [task("textkit-wrap-last-line")]
    first = asyncio.run(runner.run_all(tasks, ["CC"], settings, tmp_path, never, budget_usd=5))
    assert [(r.task, r.arm, r.resolved) for r in first] == [("textkit-wrap-last-line", "CC", True)]
    again = asyncio.run(runner.run_all(tasks, ["CC"], settings, tmp_path, never, budget_usd=5))
    assert again == []


def test_a_timeout_kills_claude_code_and_everything_it_started(
    settings: MsaConfig, tmp_path: Path, fake: Path
) -> None:
    # A wall clock of a second or so; the field is whole minutes, so set it past validation.
    quick = settings.model_copy(
        update={"limits": settings.limits.model_copy(update={"wall_clock_minutes": 0.02})}
    )
    started = time.monotonic()
    result = run("hang", quick, tmp_path)
    assert time.monotonic() - started < 60  # not the child's 300 seconds
    assert result.outcome is not None
    assert result.outcome.startswith("timed out")
    child = int(Path(f"{fake}.child").read_text())
    deadline = time.monotonic() + 5
    while _alive(child) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(child)


def test_a_timeout_keeps_spend_from_claude_codes_interrupt_report(
    settings: MsaConfig, tmp_path: Path, fake: Path
) -> None:
    quick = settings.model_copy(
        update={"limits": settings.limits.model_copy(update={"wall_clock_minutes": 0.02})}
    )
    result = run("timeout-report", quick, tmp_path)
    assert result.outcome is not None
    assert result.outcome.startswith("timed out")
    assert result.spend_usd == pytest.approx(0.42)
    assert result.input_tokens == 420


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat_file = Path(f"/proc/{pid}/stat")  # a killed child not yet reaped is a zombie
    return not (stat_file.exists() and stat_file.read_text().split()[2] == "Z")


def test_a_failure_after_claude_code_ran_is_an_error_that_keeps_its_spend(
    settings: MsaConfig, tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: object, **__: object) -> None:
        raise RuntimeError("the sandbox launcher is missing")

    monkeypatch.setattr(claude_code, "hidden_tests", broken)
    result = run("good", settings, tmp_path)
    assert result.error == "RuntimeError: the sandbox launcher is missing"
    assert result.spend_usd == pytest.approx(0.42)  # counted against the eval's cap
    assert not result.delivered
