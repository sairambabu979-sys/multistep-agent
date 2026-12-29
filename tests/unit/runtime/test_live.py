"""The live executors' edges: the stand-in, effects with no executor, refusals to guess,
and the harness's own command lines and test reports."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from msa.config import Effort, MsaConfig, Role
from msa.core.effects import (
    AwaitPlanApproval,
    Effect,
    RequestReview,
    ReviseChanges,
    RunStaticAnalysis,
    RunUnitTests,
    VerifyRelease,
)
from msa.core.events import (
    AnyEvent,
    ReviewProduced,
    StaticAnalysisFailed,
    StaticAnalysisPassed,
    UnitTestsFailed,
)
from msa.core.ids import EffectId, FindingId, RunId, TreeHash
from msa.core.values import FailureKind, Owner
from msa.llm import fake
from msa.llm.gateway import Gateway, Invocation
from msa.llm.store import MemoryResponseStore
from msa.runtime import live
from msa.runtime.artifacts import PLAN_FILE
from msa.runtime.context import RunContext, reservation
from msa.runtime.intake import ValidationExecutor
from msa.runtime.interpreter import Stalled
from msa.runtime.roles import CoderExecutor, Revisions, TesterExecutor
from msa.runtime.testing import Findings, TestSuiteExecutor, parse_junit
from msa.runtime.verify import VerifyExecutor, check_argv, outside, pytest_configuration
from msa.tools.errors import CommandUnavailable
from msa.tools.paths import Root
from msa.tools.sandbox import Completed, LocalSandbox
from tests.support.factory import BASE, T0, digest, plan_ref
from tests.support.llm import config as base_config
from tests.support.repos import git, make_repo


def effect(command: object, budget: int | None = None) -> Effect:
    return Effect.model_validate(
        {"id": "run-1:5:0", "budget_usd_micros": budget, "command": command}
    )


def test_the_review_stand_in_passes_through_and_names_itself() -> None:
    stand_ins = live.StandIns()
    tree = TreeHash("a" * 40)
    answer = asyncio.run(stand_ins.execute(effect(RequestReview(tree=tree, cycle=0), 1), now=T0))
    assert isinstance(answer, ReviewProduced)
    assert (answer.effect_id, answer.findings) == (EffectId("run-1:5:0"), ())
    assert set(live.STAND_INS) == {"request_review"}
    with pytest.raises(TypeError, match="no stand-in for verify_release"):
        asyncio.run(stand_ins.execute(effect(VerifyRelease(tree=tree)), now=T0))


def test_an_effect_without_an_executor_fails_with_a_reason() -> None:
    with pytest.raises(NotImplementedError, match="await_plan_approval has no executor"):
        asyncio.run(live.Unavailable().execute(effect(AwaitPlanApproval(plan=plan_ref())), now=T0))


def test_a_spending_effect_without_a_reservation_is_refused() -> None:
    with pytest.raises(ValueError, match="carries no budget reservation"):
        reservation(effect(RequestReview(tree=TreeHash("a" * 40), cycle=0)))


# ---------- the harness's command lines


def test_verification_commands_leave_the_testers_directories_alone() -> None:
    skip = ("tests/acceptance", "tests/repro")
    assert check_argv("ruff_check", skip) == [
        "ruff", "check", "--no-fix", "--no-cache", "--extend-exclude",
        "tests/acceptance,tests/repro", ".",
    ]  # fmt: skip
    assert check_argv("mypy", skip) == [
        "mypy",
        "--exclude",
        r"^(tests/acceptance|tests/repro)/",
        ".",
    ]
    assert check_argv("pytest", skip)[-2:] == ["--ignore=tests/acceptance", "--ignore=tests/repro"]
    assert check_argv("ruff_format_check", ()) == [
        "ruff", "format", "--check", "--diff", "--no-cache", ".",
    ]  # fmt: skip
    assert outside(["src/a.py", "tests/acceptance/t.py", "tests/acceptances.py"], skip) == [
        "src/a.py",
        "tests/acceptances.py",
    ]


def test_junit_cases_become_node_ids_with_outcomes_and_their_first_message_line() -> None:
    xml = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest">
  <testcase classname="tests.acceptance.test_x" name="test_ok" file="tests/acceptance/test_x.py"/>
  <testcase classname="tests.acceptance.test_x.TestThing" name="test_bad[1]"
            file="tests/acceptance/test_x.py">
    <failure message="assert 1 == 2&#10;where ...">trace</failure>
  </testcase>
  <testcase classname="tests.acceptance.test_x" name="test_skip" file="tests/acceptance/test_x.py">
    <skipped type="pytest.skip" message="later"/>
  </testcase>
  <testcase classname="tests.acceptance.test_x" name="test_xf" file="tests/acceptance/test_x.py">
    <skipped type="pytest.xfail" message="known"/>
  </testcase>
  <testcase classname="" name="tests.acceptance.test_y" file="tests/acceptance/test_y.py">
    <error message="collection failure"/>
  </testcase>
  <testcase classname="" name="tests.acceptance.test_z"><error message="no file"/></testcase>
</testsuite></testsuites>"""
    cases = {c.nodeid: (c.outcome, c.passed, c.message) for c in parse_junit(xml)}
    assert cases == {
        "tests/acceptance/test_x.py::test_ok": ("passed", True, ""),
        "tests/acceptance/test_x.py::TestThing::test_bad[1]": ("failed", False, "assert 1 == 2"),
        "tests/acceptance/test_x.py::test_skip": ("skipped", True, "later"),
        "tests/acceptance/test_x.py::test_xf": ("skipped", True, "xfail: known"),
        # A module that does not import is its path: what pytest accepts to rerun it.
        "tests/acceptance/test_y.py": ("failed", False, "collection failure"),
        "tests.acceptance.test_z": ("failed", False, "no file"),
    }


# ---------- efforts: journaled with the run, kept on resume


def test_a_run_keeps_the_efforts_it_started_with() -> None:
    """The environment is journaled when the run starts, so a resume rebuilds the roles at
    the same effort even after msa.toml changes."""
    config = base_config()
    started = live.LiveEnvironment(
        repo="/r", state_dir="/s", task="t", efforts={Role.CODER: Effort.LOW}
    )
    journaled = live.LiveEnvironment.model_validate(started.model_dump(mode="json"))
    assert journaled.efforts == {Role.CODER: Effort.LOW}
    later = config.with_efforts({Role.CODER: Effort.MAX})  # msa.toml edited since
    assert journaled.settings(later).models.effort_for(Role.CODER) is Effort.LOW


def test_a_run_journaled_before_efforts_were_recorded_uses_msa_toml() -> None:
    old = live.LiveEnvironment.model_validate({"repo": "/r", "state_dir": "/s", "task": "t"})
    assert old.efforts == {}
    assert old.settings(base_config()) == base_config()


# ---------- executors on a real worktree


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RunContext:
    monkeypatch.setenv("MSA_USER_PREFERENCES", str(tmp_path / "none.yaml"))
    repo = make_repo("greeter", tmp_path / "repo")
    base = base_config()
    config: MsaConfig = base.model_copy(
        update={"sandbox": base.sandbox.model_copy(update={"launcher": (sys.executable, "-m")})}
    )
    environment = live.LiveEnvironment(repo=str(repo), state_dir=str(tmp_path / "s"), task="t")
    validation = ValidationExecutor(repo, LocalSandbox(Root.at(repo), config.sandbox), task="t")
    context = live.context(
        environment,
        config,
        Gateway(fake.ScriptedClient(), config, store=MemoryResponseStore()),
        run_id=RunId("run-1"),
        validation=validation,
    )
    asyncio.run(context.worktree.ensure(TreeHash(git(repo, "rev-parse", "HEAD^{tree}"))))
    return context


def test_verification_refuses_a_tree_the_worktree_does_not_hold(run: RunContext) -> None:
    other = TreeHash("b" * 40)
    with pytest.raises(RuntimeError, match="static analysis was asked for "):
        asyncio.run(VerifyExecutor(run).execute(effect(RunStaticAnalysis(tree=other)), now=T0))


def test_testing_refuses_a_tree_the_worktree_does_not_hold(run: RunContext) -> None:
    other = TreeHash("b" * 40)
    command = RunUnitTests(tree=other, base_tree=BASE)
    with pytest.raises(RuntimeError, match=f"tests were asked for {other}"):
        asyncio.run(TestSuiteExecutor(run).execute(effect(command, 1_000), now=T0))


def test_static_checks_run_at_once_and_report_every_failure_in_config_order(
    run: RunContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first command is the slowest and the last the fastest, so they finish in reverse.
    Two fail. The report still lists them in [verify].commands order and names both."""
    timing = {"check": 0.06, "format": 0.03, "mypy": 0.0}
    failing = {"check", "mypy"}
    running = {"now": 0, "most": 0}

    async def execute(self: LocalSandbox, argv: Sequence[str], **_: object) -> Completed:
        name = next(word for word in ("check", "format", "mypy") if word in argv)
        running["now"] += 1
        running["most"] = max(running["most"], running["now"])
        await asyncio.sleep(timing[name])
        running["now"] -= 1
        code = 1 if name in failing else 0
        return Completed(" ".join(argv), code, timing[name], f"{name} output", "", 0)

    monkeypatch.setattr(LocalSandbox, "execute", execute)
    tree = asyncio.run(run.worktree.snapshot())
    answer = asyncio.run(VerifyExecutor(run).execute(effect(RunStaticAnalysis(tree=tree)), now=T0))
    assert isinstance(answer, StaticAnalysisFailed)
    report = run.files.text(answer.report)
    assert "FAILED (ruff_check, mypy)" in report
    sections = [line for line in report.splitlines() if line.startswith("## ")]
    assert sections[:3] == [
        "## ruff_check: FAILED",
        "## ruff_format_check: passed",
        "## mypy: FAILED",
    ]
    assert running["most"] == 3  # all three at once: [verify].concurrency is 3


def test_static_checks_run_one_at_a_time_with_a_concurrency_of_one(
    run: RunContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    running = {"now": 0, "most": 0}

    async def execute(self: LocalSandbox, argv: Sequence[str], **_: object) -> Completed:
        running["now"] += 1
        running["most"] = max(running["most"], running["now"])
        await asyncio.sleep(0.01)
        running["now"] -= 1
        return Completed(" ".join(argv), 0, 0.01, "", "", 0)

    monkeypatch.setattr(LocalSandbox, "execute", execute)
    run.config = run.config.model_copy(
        update={"verify": run.config.verify.model_copy(update={"concurrency": 1})}
    )
    tree = asyncio.run(run.worktree.snapshot())
    answer = asyncio.run(VerifyExecutor(run).execute(effect(RunStaticAnalysis(tree=tree)), now=T0))
    assert isinstance(answer, StaticAnalysisPassed)
    assert running["most"] == 1


def unit_tests(
    run: RunContext, monkeypatch: pytest.MonkeyPatch, module: str
) -> tuple[Findings, list[str]]:
    """UNIT_TESTING on the base tree plus one acceptance module, up to triage (stubbed: it
    would ask the model). Returns what the stage found and the JUnit reports it wrote."""
    base = asyncio.run(run.worktree.snapshot())
    path = run.worktree.path / "tests" / "acceptance" / "test_new.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(module)
    tree = asyncio.run(run.worktree.snapshot())
    seen: list[Findings] = []

    async def triage(*args: object) -> None:  # stands in for TestSuiteExecutor._triage
        found = args[-1]
        assert isinstance(found, Findings)
        seen.append(found)

    monkeypatch.setattr(TestSuiteExecutor, "_triage", triage)
    command = RunUnitTests(tree=tree, base_tree=base)
    asyncio.run(TestSuiteExecutor(run).execute(effect(command, 1_000), now=T0))
    assert len(seen) == 1, "the stage did not reach triage"
    reports = sorted(p.name for p in (run.files.directory / "junit").rglob("*.xml"))
    return seen[0], reports


FAILS = 'def test_says_hello() -> None:\n    said = ["hello"]\n    assert said == ["goodbye"]\n'
ERRORS = (
    "import pytest\n\n\n@pytest.fixture\ndef helper() -> None:\n"
    "    raise ImportError(\"no module named 'helper'\")\n\n\n"
    "def test_uses_it(helper: None) -> None:\n    assert helper is None\n"
)


def test_the_base_run_is_skipped_once_an_acceptance_test_fails_on_head(
    run: RunContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The head tree already fails the stage, so the base tree's run could change nothing:
    no scratch worktree, no before.xml. Fail-before waits for a revised tree."""
    found, reports = unit_tests(run, monkeypatch, FAILS)
    assert found.matrix == [("tests/acceptance/test_new.py::test_says_hello", "not judged", "fail")]
    assert "before.xml" not in reports
    assert not run.base_worktree.path.exists()
    assert any(
        s.startswith("## Fail-before on the base tree: not judged yet") for s in found.sections
    )
    assert found.rejected == []  # nothing is rejected for a run that did not happen
    # A test's own failure is still rerun, to tell a flake apart.
    assert [r for r in reports if r.startswith("rerun-")] == [
        "rerun-0.xml",
        "rerun-1.xml",
        "rerun-2.xml",
    ]


def test_a_test_that_errored_is_not_rerun(run: RunContext, monkeypatch: pytest.MonkeyPatch) -> None:
    """An error in a fixture (here an import) comes back on every rerun: it is a consistent
    failure, triaged at once."""
    found, reports = unit_tests(run, monkeypatch, ERRORS)
    (failure,) = found.failures
    assert failure.nodeid == "tests/acceptance/test_new.py::test_uses_it"
    assert failure.error
    assert not [r for r in reports if r.startswith("rerun-")]
    assert found.flaky == {}


def test_a_check_that_cannot_run_fails_the_effect_not_the_code(run: RunContext) -> None:
    run.config = run.config.model_copy(
        update={"sandbox": run.config.sandbox.model_copy(update={"launcher": ("no-such-tool",)})}
    )
    tree = asyncio.run(run.worktree.snapshot())
    with pytest.raises(CommandUnavailable, match="no-such-tool is not installed"):
        asyncio.run(VerifyExecutor(run).execute(effect(RunStaticAnalysis(tree=tree)), now=T0))


def test_no_acceptance_tests_is_the_testers_problem_and_needs_no_model(run: RunContext) -> None:
    tree = asyncio.run(run.worktree.snapshot())
    command = RunUnitTests(tree=tree, base_tree=tree)
    answer = asyncio.run(TestSuiteExecutor(run).execute(effect(command, 1_000), now=T0))
    assert isinstance(answer, UnitTestsFailed)
    assert (answer.triage.kind, answer.triage.owner) == (FailureKind.TEST_BUG, Owner.TESTER)
    report = run.files.text(answer.report)
    assert "No acceptance tests were written" in report
    assert "tests/acceptance/" in report


def test_triage_reuses_the_original_failure_report_after_a_pause(
    run: RunContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    run.files.write(
        PLAN_FILE,
        '{"summary":"test","steps":[{"description":"test","files":[]}],'
        '"acceptance_criteria":["test"],"risks":[]}',
    )
    prompts: list[str] = []

    async def unavailable(
        _effect: Effect, invocation: Invocation[Any], *, now: datetime
    ) -> AnyEvent:
        prompts.append(invocation.prompt)
        raise Stalled("model API unavailable")

    monkeypatch.setattr(run, "invoke", unavailable)
    executor = TestSuiteExecutor(run)
    triage_effect = effect(RunUnitTests(tree=BASE, base_tree=BASE), 1_000)
    for elapsed in ("0.1s", "9.9s"):
        findings = Findings(sections=[f"## The repository's tests: {elapsed}"])
        with pytest.raises(Stalled, match="model API unavailable"):
            asyncio.run(executor._triage(triage_effect, BASE, T0, findings))

    assert len(prompts) == 2
    assert prompts[0] == prompts[1]
    assert "0.1s" in prompts[0]
    assert "9.9s" not in prompts[0]
    assert len(run.files.records("triage-inputs.jsonl")) == 1


def test_testing_runs_on_exactly_the_tree_and_says_what_it_removed(run: RunContext) -> None:
    (run.worktree.path / ".gitignore").write_text("local.txt\n")
    tree = asyncio.run(run.worktree.snapshot())
    (run.worktree.path / "local.txt").write_text("in no tree\n")
    command = RunUnitTests(tree=tree, base_tree=tree)
    answer = asyncio.run(TestSuiteExecutor(run).execute(effect(command, 1_000), now=T0))
    assert isinstance(answer, UnitTestsFailed)
    report = run.files.text(answer.report)
    assert "## Files outside the tree" in report
    assert "- `local.txt`" in report
    assert not (run.worktree.path / "local.txt").exists()


def test_the_pytest_configuration_guard_ignores_what_pytest_does_not_read(
    run: RunContext,
) -> None:
    worktree = run.worktree
    base = asyncio.run(worktree.base_tree())
    tester = ["tests/acceptance", "tests/repro"]
    pyproject = worktree.path / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace('version = "0.1.0"', 'version = "0.2.0"'))
    head = asyncio.run(worktree.snapshot())
    assert asyncio.run(pytest_configuration(worktree, base, head, tester)) is None
    (worktree.path / "tests" / "conftest.py").write_text("")
    head = asyncio.run(worktree.snapshot())
    result = asyncio.run(pytest_configuration(worktree, base, head, tester))
    assert result is not None
    assert (result.name, result.passed) == ("pytest configuration", False)
    assert "- `tests/conftest.py` created" in result.output
    assert "pyproject.toml" not in result.output
    assert "tests/acceptance/, tests/repro/" in result.output


def test_revisions_go_to_their_owner_and_only_the_coder_revises_findings(run: RunContext) -> None:
    router = Revisions(CoderExecutor(run), TesterExecutor(run))
    tester_findings = ReviseChanges(owner=Owner.TESTER, tree=BASE, findings=(FindingId("f1"),))
    with pytest.raises(TypeError, match="findings are revised by the coder"):
        asyncio.run(router.execute(effect(tester_findings, 1_000), now=T0))
    coder_findings = ReviseChanges(owner=Owner.CODER, tree=BASE, findings=(FindingId("f1"),))
    with pytest.raises(FileNotFoundError, match=r"plan\.json is missing"):  # routed to the coder
        asyncio.run(router.execute(effect(coder_findings, 1_000), now=T0))
    nothing = ReviseChanges(owner=Owner.CODER, tree=BASE)
    with pytest.raises(ValueError, match="needs findings or a failure report"):
        asyncio.run(router.execute(effect(nothing, 1_000), now=T0))
    tester_revision = ReviseChanges(owner=Owner.TESTER, tree=BASE, failure_report=digest("r"))
    with pytest.raises(TypeError, match="the coder cannot revise what the tester owns"):
        asyncio.run(CoderExecutor(run).execute(effect(tester_revision, 1_000), now=T0))
