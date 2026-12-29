"""The interpreter: the imperative shell that drives the pure core against the world.

    loop:
        launch an executor task for every pending effect not already running
        wait for the next completion (or the deadline), a second at a time
        stamp it with the clock, compute the transition (pure; may be rejected)
        append the event to the journal       <- the durable commit point
        adopt the new state; stop every task whose effect it no longer waits for

Crash semantics follow from the commit point:

* An effect whose completion was journaled is **never executed again**. On resume it is no
  longer pending. This is what stops a crash from paying for the same LLM call twice.
* An effect in flight at the crash is executed again on resume (at-least-once).
  Executors receive the effect id as an idempotency key and must tolerate a repeat.

Executor failures never crash the interpreter. An exception, a malformed answer, or an
answer the core rejects becomes ``AgentFailed`` (LLM effects) or ``EffectFailed`` (the
rest), so the run fails fast with a reason instead of stalling until its deadline.

**Parking.** An executor whose effect waits on a person (a plan gate, a ruling) raises
``Parked`` instead of answering. Once every pending effect is parked, the interpreter
returns the run as it is: journaled, live and resumable, with nothing running. The
person's answer is journaled from outside (``msa approve``, ``msa rule``), and the next
``resume`` carries on from it. The core stops the run's clock meanwhile (ADR-014).

**Others write too** (ADR-025). An operator pauses or cancels a run from another process,
so after each quiet second, and whenever its own append loses the race, the driver folds
what the journal gained and stops the work it ended. An answer only a driver gives means
another one is at work: this one then steps aside, as two would pay for the same step.

**Stalling.** An executor that could not use the model API raises ``Stalled``. That says
nothing about the change, so the run pauses, keeping what it has paid for, instead of
failing (ADR-025).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Collection
from contextlib import AbstractAsyncContextManager, nullcontext
from datetime import datetime
from typing import Any, Protocol

from msa.core import RunState, Step, TransitionRejected, start, transition
from msa.core.effects import Effect
from msa.core.events import (
    AgentFailed,
    AnyEvent,
    CancelRequested,
    Completion,
    DeadlineExceeded,
    EffectFailed,
    PauseRequested,
    RunStarted,
)
from msa.core.ids import Digest, EffectId, RunId
from msa.core.values import Limits
from msa.runtime.clock import EPOCH, Clock
from msa.runtime.journal import Journal, JournalConflict

WATCH_SECONDS = 1.0  # how soon a driver notices what another process journaled
DRIVER = "msa"  # who a run its own driver paused was paused by


class Executor(Protocol):
    async def execute(self, effect: Effect, *, now: datetime) -> AnyEvent:
        """Perform ``effect`` and return its completion event.

        ``effect.id`` is an idempotency key: after a crash, an effect that was in flight is
        executed again with the same id.
        """
        ...


class Observer:
    """Hook points around every durable boundary. All no-ops; override what you need.

    Tracing (M9) and the crash-recovery tests both plug in here.
    """

    def effect_started(self, effect: Effect) -> None:
        """An executor task is about to run ``effect``."""

    def before_commit(self, event: AnyEvent, step: Step) -> None:
        """A transition was computed; the event is not yet durable."""

    def after_commit(self, event: AnyEvent, step: Step) -> None:
        """The event is durable, whoever journaled it; its new effects are not yet launched."""

    def rejected(self, event: AnyEvent, error: TransitionRejected) -> None:
        """The core rejected an event; nothing changed."""


class Parked(Exception):
    """Raised by an executor whose effect waits on a person; the message says how to answer."""


class Stalled(Exception):
    """Raised by an executor that could not use the model API; the message says why."""


class _Superseded(Exception):
    """Another driver answered an effect of this run."""


# None as the event: the effect parked.
type Inbox = asyncio.Queue[tuple[EffectId | None, AnyEvent | None]]


class Interpreter:
    def __init__(
        self,
        journal: Journal,
        executor: Executor,
        *,
        clock: Clock,
        observer: Observer | None = None,
        on_outcome: Callable[[RunState], None] | None = None,
        on_park: Callable[[RunState], None] | None = None,
        snapshot_every: int = 50,
        exclusive: Callable[[], AbstractAsyncContextManager[None]] = nullcontext,
    ) -> None:
        """``exclusive`` is held while a run is driven, so that one process drives it."""
        if snapshot_every < 1:
            raise ValueError("snapshot_every must be positive")
        self._journal = journal
        self._executor = executor
        self._clock = clock
        self._observer = observer or Observer()
        self._on_outcome = on_outcome
        self._on_park = on_park
        self._snapshot_every = snapshot_every
        self._exclusive = exclusive
        self._inbox: Inbox | None = None

    # ---------- entry points

    async def start(
        self,
        *,
        run_id: RunId,
        task_digest: Digest,
        limits: Limits,
        environment: dict[str, Any],
    ) -> RunState:
        first = RunStarted(
            at=self._clock.start_time(), run_id=run_id, task_digest=task_digest, limits=limits
        )
        step = start(first)
        self._observer.before_commit(first, step)
        self._journal.create(environment, first, step.state)
        self._observer.after_commit(first, step)
        async with self._exclusive():
            return await self._drive(step.state)

    async def resume(self, run_id: RunId) -> RunState:
        async with self._exclusive():
            return await self._drive(self._journal.load(run_id))

    def request_cancel(self, reason: str) -> None:
        """Cancel the run being driven: a terminal, journaled ABORTED outcome.

        (Interrupting the process instead, e.g. Ctrl-C, leaves the run resumable.)
        """
        if self._inbox is None:
            raise RuntimeError("no run is being driven")
        # Any `at` will do: every event is restamped by the clock when it is committed.
        self._inbox.put_nowait((None, CancelRequested(at=EPOCH, reason=reason)))

    # ---------- the loop

    async def _drive(self, state: RunState) -> RunState:
        inbox: Inbox = asyncio.Queue()
        self._inbox = inbox
        tasks: dict[EffectId, asyncio.Task[None]] = {}
        parked: set[EffectId] = set()
        try:
            while not state.is_terminal:
                for effect in state.pending:
                    if effect.id not in tasks:
                        tasks[effect.id] = asyncio.create_task(self._run(effect, state, inbox))
                if state.pending and all(e.id in parked for e in state.pending):
                    break  # waiting on a person, and nothing else is running
                source, event = await self._next(state, inbox)
                if event is None and source is not None:
                    parked.add(source)
                    continue
                try:
                    after = (
                        self._catch_up(state)
                        if event is None  # a quiet second: has anyone else written?
                        else self._commit(state, source, event)
                    )
                except JournalConflict:
                    after = self._catch_up(state)
                    if after is state:
                        raise  # nobody wrote first, so nothing explains it
                    if not isinstance(event, DeadlineExceeded):  # `_next` decides that afresh
                        inbox.put_nowait((source, event))  # offer the answer again
                state = after
                await self._stop(tasks, keep={e.id for e in state.pending})
        except _Superseded:
            return self._journal.load(state.run_id)
        finally:
            self._inbox = None
            await self._stop(tasks, keep=())
        self.settled(state)
        return state

    @staticmethod
    async def _stop(
        tasks: dict[EffectId, asyncio.Task[None]], *, keep: Collection[EffectId]
    ) -> None:
        """Cancel the tasks of every other effect, and wait until they have stopped."""
        over = [effect_id for effect_id in tasks if effect_id not in keep]
        for effect_id in over:
            tasks[effect_id].cancel()
        await asyncio.gather(*(tasks[i] for i in over), return_exceptions=True)
        for effect_id in over:
            del tasks[effect_id]

    @property
    def executor(self) -> Executor:
        return self._executor

    def settled(self, state: RunState) -> None:
        """What happens when driving stops: a terminal run publishes its outcome, a parked
        one writes what it waits for. Published here rather than on the PublishOutcome
        effect, so that resuming an already-terminal run publishes again: at-least-once."""
        if not state.is_terminal:
            if self._on_park is not None:
                self._on_park(state)
        elif self._on_outcome is not None:
            self._on_outcome(state)

    async def _next(self, state: RunState, inbox: Inbox) -> tuple[EffectId | None, AnyEvent | None]:
        """The next event, with the effect it answers; no event when that effect parked,
        and neither after a quiet second."""
        budget = self._clock.wait_budget(state)
        quiet = budget is None or budget > WATCH_SECONDS
        try:
            source, event = await asyncio.wait_for(
                inbox.get(), timeout=WATCH_SECONDS if quiet else budget
            )
        except TimeoutError:
            return None, None if quiet else DeadlineExceeded(at=self._clock.stamp(state))
        if event is None:
            return source, None
        # The shell owns time: stamp on commit, so concurrent completions stay monotonic.
        return source, event.model_copy(update={"at": self._clock.stamp(state)})

    def _catch_up(self, state: RunState) -> RunState:
        """``state`` with what others journaled since: a pause, a cancel, a person's answer."""
        for event in self._journal.events(state.run_id, after=state.seq):
            effect = (
                state.pending_effect(event.effect_id) if isinstance(event, Completion) else None
            )
            if effect is not None and not effect.command.human:
                raise _Superseded
            step = transition(state, event)
            self._observer.after_commit(event, step)
            state = step.state
        return state

    def _commit(self, state: RunState, source: EffectId | None, event: AnyEvent) -> RunState:
        decided = decide(state, source, event, on_rejected=self._observer.rejected)
        if decided is None:
            return state
        step, event = decided
        self._observer.before_commit(event, step)
        snapshot = snapshot_due(step.state, self._snapshot_every)
        self._journal.append(event, step.state, snapshot=snapshot)
        self._observer.after_commit(event, step)
        return step.state

    async def _run(self, effect: Effect, state: RunState, inbox: Inbox) -> None:
        self._observer.effect_started(effect)
        event = await execute_effect(self._executor, effect, now=self._clock.stamp(state))
        inbox.put_nowait((effect.id, event))  # unbounded queue: never blocks


# ---------- the rules any driver of the core follows (this one, and msa.runtime.temporal)


async def execute_effect(executor: Executor, effect: Effect, *, now: datetime) -> AnyEvent | None:
    """``effect``'s completion; a pause when the model API could not be used (``Stalled``);
    or None when it waits on a person (``Parked``). Executor bugs become failure events,
    never crashes: an exception, or an answer that is not this effect's completion."""
    try:
        event = await executor.execute(effect, now=now)
    except asyncio.CancelledError:
        raise
    except Parked:
        return None
    except Stalled as exc:
        return PauseRequested(at=now, by=DRIVER, reason=str(exc), keeps_effects=True)
    except Exception as exc:
        return failure(effect, f"{type(exc).__name__}: {exc}", now)
    if not (isinstance(event, Completion) and event.effect_id == effect.id):
        return failure(effect, f"executor returned {type(event).__name__} for {effect.id}", now)
    return event


def decide(
    state: RunState,
    source: EffectId | None,
    event: AnyEvent,
    *,
    on_rejected: Callable[[AnyEvent, TransitionRejected], None] | None = None,
) -> tuple[Step, AnyEvent] | None:
    """The step ``event`` takes, and the event to journal for it; None to drop it.

    An answer the core rejects from an executor for its own pending effect is an executor
    bug: the run fails loudly rather than stalling. Any other rejected event is dropped: a
    stale answer, or the second pause when two steps stall at once."""
    try:
        return transition(state, event), event
    except TransitionRejected as rejected:
        if on_rejected is not None:
            on_rejected(event, rejected)
        effect = state.pending_effect(source) if source else None
        if effect is None:
            return None
        failed = failure(effect, f"executor answer rejected: {rejected}", event.at)
        return transition(state, failed), failed


def snapshot_due(state: RunState, every: int) -> bool:
    return state.is_terminal or state.seq % every == 0


def failure(effect: Effect, error: str, at: datetime) -> AnyEvent:
    if effect.command.spends:
        return AgentFailed(at=at, effect_id=effect.id, error=error)
    return EffectFailed(at=at, effect_id=effect.id, error=error)
