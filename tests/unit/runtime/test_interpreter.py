"""The shell's failure handling: every way an executor can misbehave ends the run with a
reason, never a crash or a silent stall."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from msa.cli import app
from msa.core import RunState, TransitionRejected, transition
from msa.core.effects import AwaitPlanApproval, AwaitResume, Effect, RunUnitTests
from msa.core.events import (
    AnyEvent,
    PlanApproved,
    StaticAnalysisPassed,
    UnitTestsPassed,
)
from msa.core.ids import EffectId, RunId
from msa.core.values import OutcomeReason, Phase, PlanGate
from msa.runtime import control
from msa.runtime.clock import Clock, LogicalClock, SystemClock
from msa.runtime.interpreter import Interpreter, Observer, Parked, Stalled
from msa.runtime.journal import JournalConflict, SqliteJournal
from msa.runtime.simulation import (
    BASE,
    Profile,
    SimulatedEnvironment,
    SimulationConfig,
    digest,
)
from tests.support.driver import Driver
from tests.support.factory import limits, run_started

RUN = RunId("run-1")
HAPPY = SimulationConfig(seed=0, profile=Profile.HAPPY)


class Scripted:
    """The happy simulation, except for one effect kind, which misbehaves as instructed."""

    def __init__(self, kind: str, behavior: str) -> None:
        self.kind, self.behavior = kind, behavior
        self.cancelled: list[EffectId] = []
        self.calls: list[str] = []
        self._happy = SimulatedEnvironment(HAPPY)

    async def execute(self, effect: Effect, *, now: datetime) -> AnyEvent:
        self.calls.append(effect.command.kind)
        if effect.command.kind != self.kind:
            return await self._happy.execute(effect, now=now)
        match self.behavior:
            case "raise":
                raise RuntimeError("boom")
            case "wrong-id":
                event = self._happy.answer(effect, now)
                return event.model_copy(update={"effect_id": EffectId("run-1:999:0")})
            case "stale-tree":
                return StaticAnalysisPassed(at=now, effect_id=effect.id, tree=BASE)
            case "hang":
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    self.cancelled.append(effect.id)
                    raise
        raise AssertionError(self.behavior)  # pragma: no cover


@pytest.fixture
def journal(tmp_path: Path) -> Iterator[SqliteJournal]:
    with SqliteJournal(tmp_path / "runs.db") as opened:
        yield opened


def run(interpreter: Interpreter, **limit_overrides: object) -> RunState:
    return asyncio.run(
        interpreter.start(
            run_id=RUN,
            task_digest=digest("t"),
            limits=limits(**limit_overrides),
            environment=HAPPY.model_dump(mode="json"),
        )
    )


def test_the_happy_path_completes_and_publishes_once(journal: SqliteJournal) -> None:
    published: list[RunState] = []
    interpreter = Interpreter(
        journal, SimulatedEnvironment(HAPPY), clock=LogicalClock(), on_outcome=published.append
    )
    final = run(interpreter)
    assert final.phase is Phase.COMPLETED
    assert published == [final]
    assert journal.load(RUN) == final


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("request_plan", OutcomeReason.AGENT_FAILED),  # an LLM effect
        ("integrate_build", OutcomeReason.EFFECT_FAILED),  # a non-LLM effect
    ],
)
def test_an_executor_exception_fails_the_run_with_its_message(
    journal: SqliteJournal, kind: str, reason: OutcomeReason
) -> None:
    final = run(Interpreter(journal, Scripted(kind, "raise"), clock=LogicalClock()))
    assert final.outcome is not None
    assert (final.outcome.reason, final.outcome.detail) == (reason, "RuntimeError: boom")


def test_an_answer_for_the_wrong_effect_fails_the_run(journal: SqliteJournal) -> None:
    final = run(
        Interpreter(journal, Scripted("run_static_analysis", "wrong-id"), clock=LogicalClock())
    )
    assert final.outcome is not None
    assert final.outcome.reason is OutcomeReason.EFFECT_FAILED
    assert "executor returned StaticAnalysisPassed" in final.outcome.detail


def test_an_answer_the_core_rejects_fails_the_run_instead_of_stalling(
    journal: SqliteJournal,
) -> None:
    rejected: list[str] = []

    class Watch(Observer):
        def rejected(self, event: AnyEvent, error: TransitionRejected) -> None:
            rejected.append(str(error))

    interpreter = Interpreter(
        journal,
        Scripted("run_static_analysis", "stale-tree"),
        clock=LogicalClock(),
        observer=Watch(),
    )
    final = run(interpreter)
    assert final.outcome is not None
    assert final.outcome.reason is OutcomeReason.EFFECT_FAILED
    assert final.outcome.detail.startswith("executor answer rejected: stale_evidence")
    assert len(rejected) == 1


def test_a_hung_effect_is_cut_off_by_the_wall_clock_deadline(journal: SqliteJournal) -> None:
    executor = Scripted("implement_plan", "hang")
    interpreter = Interpreter(journal, executor, clock=SystemClock())
    final = run(interpreter, wall_clock=timedelta(milliseconds=200))
    assert final.outcome is not None
    assert final.outcome.reason is OutcomeReason.DEADLINE_EXCEEDED
    assert len(executor.cancelled) == 1  # the hung executor was cancelled, not leaked


def test_request_cancel_aborts_the_run_and_cancels_in_flight_work(journal: SqliteJournal) -> None:
    executor = Scripted("implement_plan", "hang")
    interpreter = Interpreter(journal, executor, clock=LogicalClock())

    async def scenario() -> RunState:
        driving = asyncio.create_task(
            interpreter.start(
                run_id=RUN,
                task_digest=digest("t"),
                limits=limits(),
                environment=HAPPY.model_dump(mode="json"),
            )
        )
        while "implement_plan" not in executor.calls:
            await asyncio.sleep(0)
        interpreter.request_cancel("operator")
        return await driving

    final = asyncio.run(scenario())
    assert final.outcome is not None
    assert (final.outcome.reason, final.outcome.detail) == (OutcomeReason.CANCELLED, "operator")
    assert len(executor.cancelled) == 1
    assert journal.load(RUN) == final


def test_request_cancel_needs_a_run_in_progress(journal: SqliteJournal) -> None:
    interpreter = Interpreter(journal, SimulatedEnvironment(HAPPY), clock=LogicalClock())
    with pytest.raises(RuntimeError, match="no run is being driven"):
        interpreter.request_cancel("too early")


def test_resuming_a_finished_run_executes_nothing_and_publishes_again(
    journal: SqliteJournal,
) -> None:
    final = run(Interpreter(journal, SimulatedEnvironment(HAPPY), clock=LogicalClock()))
    executor = Scripted("none", "raise")
    published: list[RunState] = []
    again = Interpreter(journal, executor, clock=LogicalClock(), on_outcome=published.append)
    assert asyncio.run(again.resume(RUN)) == final
    assert executor.calls == []
    assert published == [final]


def test_a_rival_writer_wins_and_the_interpreter_adopts_its_history(
    journal: SqliteJournal, tmp_path: Path
) -> None:
    """`msa cancel` from another process lands mid-run: the next commit conflicts, and the
    interpreter returns the journal's (cancelled) state instead of overwriting it."""

    class CancelsFromOutside:
        def __init__(self) -> None:
            self._happy = SimulatedEnvironment(HAPPY)

        async def execute(self, effect: Effect, *, now: datetime) -> AnyEvent:
            command = effect.command
            if isinstance(command, RunUnitTests):
                # The real command, through its own connection, as another process would.
                result = CliRunner().invoke(app, ["cancel", RUN, "--db", str(journal.path)])
                assert result.exit_code == 0, result.output
                return UnitTestsPassed(at=now, effect_id=effect.id, tree=command.tree)
            return await self._happy.execute(effect, now=now)

    final = run(Interpreter(journal, CancelsFromOutside(), clock=LogicalClock()))
    assert final.phase is Phase.CANCELLED
    assert journal.load(RUN) == final


def test_snapshot_interval_must_be_positive(journal: SqliteJournal) -> None:
    with pytest.raises(ValueError, match="positive"):
        Interpreter(journal, SimulatedEnvironment(HAPPY), clock=LogicalClock(), snapshot_every=0)


def test_logical_time_makes_runs_reproducible(tmp_path: Path) -> None:
    finals = []
    for name in ("a", "b"):
        with SqliteJournal(tmp_path / f"{name}.db") as journal:
            config = SimulationConfig(seed=42)
            interpreter = Interpreter(journal, SimulatedEnvironment(config), clock=LogicalClock())
            finals.append(
                asyncio.run(
                    interpreter.start(
                        run_id=RUN,
                        task_digest=digest("t"),
                        limits=limits(),
                        environment=config.model_dump(mode="json"),
                    )
                )
            )
    assert finals[0] == finals[1]


def _live(journal: SqliteJournal) -> RunState:
    d = Driver()
    d.intake()
    d.plan()  # BUILDING: two effects pending
    journal.create({"kind": "test"}, run_started(), d.steps[0].state)
    for event, step in zip(d.events[1:], d.steps[1:], strict=True):
        journal.append(event, step.state, snapshot=False)
    return d.state


def test_defensive_a_stale_answer_is_dropped_without_touching_the_journal(
    journal: SqliteJournal,
) -> None:
    state = _live(journal)
    seen: list[str] = []

    class Watch(Observer):
        def rejected(self, event: AnyEvent, error: TransitionRejected) -> None:
            seen.append(error.reason)

    interpreter = Interpreter(
        journal, SimulatedEnvironment(HAPPY), clock=LogicalClock(), observer=Watch()
    )
    stale = StaticAnalysisPassed(at=state.updated_at, effect_id=EffectId("run-1:1:0"), tree=BASE)
    assert interpreter._commit(state, EffectId("run-1:1:0"), stale) is state
    assert seen == ["unknown_effect"]
    assert journal.load(RUN) == state


# ---------- others write too (ADR-025)


class Interrupted:
    """The happy simulation, except that while the Coder works, ``act`` is done to the run
    through another connection, as another process would. The Coder then answers after
    ``answers_in`` seconds, or never. A pause parks, as it does in a live run."""

    def __init__(
        self, journal: SqliteJournal, act: Callable[[SqliteJournal], object], answers_in: float
    ) -> None:
        self.path, self.act, self.answers_in = journal.path, act, answers_in
        self.log: list[str] = []
        self._happy = SimulatedEnvironment(HAPPY)

    async def execute(self, effect: Effect, *, now: datetime) -> AnyEvent:
        if isinstance(effect.command, AwaitResume):
            raise Parked("ask a person")
        if effect.command.kind == "implement_plan":
            self.log.append("started")
            await asyncio.sleep(0.02)  # the Tester finishes: only the Coder is at work
            with SqliteJournal(self.path) as theirs:
                self.act(theirs)
            try:
                await asyncio.sleep(self.answers_in)
            except asyncio.CancelledError:
                await asyncio.sleep(0.02)  # stopping takes a moment
                self.log.append("stopped")
                raise
        return await self._happy.execute(effect, now=now)


NEVER = 60.0


def _pause(journal: SqliteJournal, clock: Clock | None = None) -> None:
    control.pause(journal, RUN, clock or LogicalClock(), by="grace", reason="lunch")


def _pause_and_resume(journal: SqliteJournal) -> None:
    _pause(journal)
    control.resume(journal, RUN, LogicalClock(), by="grace")


def _cancel(journal: SqliteJournal) -> None:
    control.cancel(journal, RUN, LogicalClock(), reason="enough")


@pytest.fixture
def attentive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("msa.runtime.interpreter.WATCH_SECONDS", 0.01)


@pytest.mark.usefixtures("attentive")
@pytest.mark.parametrize(
    ("act", "phase", "event"),
    [
        (_pause, Phase.PAUSED, "PauseRequested"),
        (_cancel, Phase.CANCELLED, "CancelRequested"),
    ],
)
def test_work_stops_when_another_process_pauses_or_cancels_the_run(
    journal: SqliteJournal, act: Callable[[SqliteJournal], object], phase: Phase, event: str
) -> None:
    executor = Interrupted(journal, act, NEVER)
    seen: list[str] = []
    settled: list[RunState] = []

    class Watch(Observer):
        def after_commit(self, event: AnyEvent, step: Any) -> None:
            seen.append(type(event).__name__)

    @asynccontextmanager
    async def exclusive() -> AsyncIterator[None]:
        executor.log.append("held")
        yield
        executor.log.append("released")

    interpreter = Interpreter(
        journal,
        executor,
        clock=LogicalClock(),
        observer=Watch(),
        on_park=settled.append,
        on_outcome=settled.append,
        exclusive=exclusive,
    )
    final = run(interpreter)
    assert final.phase is phase
    assert executor.log == ["held", "started", "stopped", "released"]
    assert seen[-1] == event  # the timeline shows what others did
    assert settled == [final] == [journal.load(RUN)]


@pytest.mark.parametrize(
    ("watch", "answers_in"),
    [(0.01, 0.1), (NEVER, 0.0)],
    ids=["seen-while-it-works", "seen-when-it-answers"],
)
def test_a_pause_resumed_at_once_does_not_disturb_the_work(
    journal: SqliteJournal, monkeypatch: pytest.MonkeyPatch, watch: float, answers_in: float
) -> None:
    """Nor is the answer lost whose commit finds that the journal moved on."""
    monkeypatch.setattr("msa.runtime.interpreter.WATCH_SECONDS", watch)
    executor = Interrupted(journal, _pause_and_resume, answers_in)
    final = run(Interpreter(journal, executor, clock=LogicalClock()))
    assert final.phase is Phase.COMPLETED
    assert executor.log == ["started"]
    assert journal.verify(RUN).ok


@pytest.mark.usefixtures("attentive")
def test_a_driver_steps_aside_when_another_one_is_at_work(journal: SqliteJournal) -> None:
    """Two would each pay for every step from here on."""

    def answer_it(theirs: SqliteJournal) -> None:
        state = theirs.load(RUN)
        (effect,) = state.pending
        event = SimulatedEnvironment(HAPPY).answer(effect, LogicalClock().stamp(state))
        theirs.append(event, transition(state, event).state, snapshot=False)

    executor = Interrupted(journal, answer_it, NEVER)
    settled: list[RunState] = []
    interpreter = Interpreter(journal, executor, clock=LogicalClock(), on_park=settled.append)
    final = run(interpreter)
    assert executor.log == ["started", "stopped"]
    assert [e.command.kind for e in final.pending] == ["integrate_build"]
    assert final == journal.load(RUN)
    assert settled == []  # the other driver reports


def test_a_pause_noticed_only_at_the_deadline_still_stops_the_clock(
    journal: SqliteJournal,
) -> None:
    executor = Interrupted(journal, lambda theirs: _pause(theirs, SystemClock()), NEVER)
    interpreter = Interpreter(journal, executor, clock=SystemClock())
    final = run(interpreter, wall_clock=timedelta(milliseconds=300))  # within the first second
    assert final.phase is Phase.PAUSED


def test_a_conflict_that_nothing_explains_is_raised_not_retried_for_ever(
    journal: SqliteJournal, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: Any, **__: Any) -> None:
        raise JournalConflict("expected head 1, found 0")

    monkeypatch.setattr(journal, "append", refuse)
    with pytest.raises(JournalConflict, match="found 0"):
        run(Interpreter(journal, SimulatedEnvironment(HAPPY), clock=LogicalClock()))


def test_steps_that_stall_pause_the_run_once_and_carry_on_when_it_is_resumed(
    journal: SqliteJournal,
) -> None:
    class Offline:
        """The model API is down when the Coder and the Tester first ask."""

        def __init__(self) -> None:
            self.asked: list[Effect] = []
            self._happy = SimulatedEnvironment(HAPPY)

        async def execute(self, effect: Effect, *, now: datetime) -> AnyEvent:
            if isinstance(effect.command, AwaitResume):
                raise Parked("ask a person")
            if effect.command.kind in {"implement_plan", "author_acceptance_tests"}:
                self.asked.append(effect)
                if len(self.asked) <= 2:
                    raise Stalled("the model API could not be used: connection")
            return await self._happy.execute(effect, now=now)

    executor = Offline()
    interpreter = Interpreter(journal, executor, clock=LogicalClock())
    paused = run(interpreter)
    assert (paused.phase, paused.outcome) == (Phase.PAUSED, None)
    assert [e.command for e in paused.pending] == [
        AwaitResume(reason="the model API could not be used: connection")
    ]
    control.resume(journal, RUN, LogicalClock(), by="grace")
    assert asyncio.run(interpreter.resume(RUN)).phase is Phase.COMPLETED
    assert [type(e).__name__ for e in journal.events(RUN)].count("PauseRequested") == 1
    # Their ids and their budgets, so what they paid for can be replayed.
    assert executor.asked[:2] == executor.asked[2:]


# ---------- parking: an effect a person answers


class Gatekeeper:
    """The happy simulation, except that a person answers the plan gate."""

    def __init__(self) -> None:
        self._happy = SimulatedEnvironment(HAPPY)

    async def execute(self, effect: Effect, *, now: datetime) -> AnyEvent:
        if isinstance(effect.command, AwaitPlanApproval):
            raise Parked("ask a person")
        return await self._happy.execute(effect, now=now)


def test_an_effect_waiting_on_a_person_parks_the_run_until_it_is_answered(
    journal: SqliteJournal,
) -> None:
    parked: list[RunState] = []
    finished: list[RunState] = []
    interpreter = Interpreter(
        journal,
        Gatekeeper(),
        clock=LogicalClock(),
        on_park=parked.append,
        on_outcome=finished.append,
    )
    state = run(interpreter, plan_gate=PlanGate.HUMAN)
    assert state.phase is Phase.PLAN_APPROVAL
    assert (parked, finished) == ([state], [])  # live and resumable, nothing published
    assert journal.load(RUN) == state
    assert asyncio.run(interpreter.resume(RUN)).phase is Phase.PLAN_APPROVAL  # still parked

    (gate,) = state.pending
    answer = PlanApproved(at=state.updated_at + timedelta(hours=2), effect_id=gate.id, by="ada")
    journal.append(answer, transition(state, answer).state, snapshot=True)
    final = asyncio.run(interpreter.resume(RUN))
    assert final.phase is Phase.COMPLETED
    assert finished == [final]
    # Two hours at the plan gate, plus the simulated release approval's one logical second.
    assert final.paused == timedelta(hours=2, seconds=1)


def test_the_wall_clock_does_not_run_while_a_person_is_asked() -> None:
    d = Driver(limits(plan_gate=PlanGate.HUMAN))
    d.intake()
    assert SystemClock().wait_budget(d.state) is not None
    d.plan()
    assert d.state.waiting_since is not None
    assert SystemClock().wait_budget(d.state) is None
