"""Operator and approver actions on a journaled run, shared by the CLI and the API.

Every action builds one event, runs it through the core (which validates it: a person,
never an agent; the right effect pending; a legal verdict), and appends it to the journal
with compare-and-set. Nothing here drives the run: the caller resumes it if it wants to.

The actions map to the permissions of ADR-015 §4:

| action | event | who |
|---|---|---|
| pause | PauseRequested | operator |
| resume | Resumed (when paused) | operator |
| cancel | CancelRequested | operator |
| unblock | Unblocked | operator |
| approve, reject | PlanApproved/PlanRejected, ReleaseApproved/ReleaseRejected | approver |
| abort | HumanAborted, at any question | approver |
| rule | HumanRuled | approver |
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from msa.core import RunState, transition
from msa.core.effects import (
    AwaitHumanRuling,
    AwaitPlanApproval,
    AwaitReleaseApproval,
    AwaitResume,
    AwaitUnblock,
    Command,
    Effect,
)
from msa.core.events import (
    CancelRequested,
    Completion,
    EventBase,
    HumanAborted,
    HumanRuled,
    PauseRequested,
    PlanApproved,
    PlanRejected,
    ReleaseApproved,
    ReleaseRejected,
    Resumed,
    Unblocked,
)
from msa.core.ids import FindingId, RunId
from msa.core.values import PublishMode, Resolution, Verdict
from msa.runtime.clock import Clock
from msa.runtime.journal import SqlJournal

GATES: tuple[type[Command], ...] = (AwaitPlanApproval, AwaitReleaseApproval)
QUESTIONS: tuple[type[Command], ...] = (
    AwaitPlanApproval,
    AwaitReleaseApproval,
    AwaitHumanRuling,
    AwaitUnblock,
    AwaitResume,
)
type Decision = Literal["approve", "reject"]


class Ledger(Protocol):
    """Where an action reads the run and records its event: the journal, or ``Deferred``."""

    def load(self, run_id: RunId) -> RunState: ...

    def append(self, event: EventBase, state: RunState, *, snapshot: bool) -> None: ...


@dataclass
class Deferred:
    """Reads the journal, but keeps each accepted event instead of appending it: for a run
    whose driver journals its own events (a Temporal workflow), which is sent them."""

    journal: SqlJournal
    events: list[EventBase] = field(default_factory=list)

    def load(self, run_id: RunId) -> RunState:
        return self.journal.load(run_id)

    def append(self, event: EventBase, state: RunState, *, snapshot: bool) -> None:
        self.events.append(event)


class NotWaiting(ValueError):
    """The run is not waiting for the answer given."""


@dataclass(frozen=True, slots=True)
class Done:
    event: EventBase
    state: RunState


def _commit(journal: Ledger, state: RunState, event: EventBase) -> Done:
    step = transition(state, event)  # raises TransitionRejected; the journal is untouched
    journal.append(event, step.state, snapshot=True)
    return Done(event, step.state)


def _pending(state: RunState, kinds: Sequence[type[Command]]) -> Effect:
    effect = next((e for e in state.pending if isinstance(e.command, tuple(kinds))), None)
    if effect is None:
        waiting = ", ".join(e.command.kind for e in state.pending) or "nothing"
        wanted = " or ".join(k.model_fields["kind"].default for k in kinds)
        raise NotWaiting(
            f"run {state.run_id} is not waiting for {wanted}: it is {state.phase.name}, "
            f"waiting for {waiting}"
        )
    return effect


def answer(
    journal: Ledger,
    run_id: RunId,
    clock: Clock,
    kinds: Sequence[type[Command]],
    make: Callable[[Effect, datetime], Completion],
) -> Done:
    state = journal.load(run_id)
    effect = _pending(state, kinds)
    return _commit(journal, state, make(effect, clock.stamp(state)))


def pause(journal: Ledger, run_id: RunId, clock: Clock, *, by: str, reason: str) -> Done:
    state = journal.load(run_id)
    event = PauseRequested(at=clock.stamp(state), by=by, reason=reason, keeps_effects=True)
    return _commit(journal, state, event)


def cancel(journal: Ledger, run_id: RunId, clock: Clock, *, reason: str) -> Done:
    state = journal.load(run_id)
    return _commit(journal, state, CancelRequested(at=clock.stamp(state), reason=reason))


def resume(journal: Ledger, run_id: RunId, clock: Clock, *, by: str) -> Done | None:
    """Answer a pause. None when the run is not paused (there is nothing to answer, and
    driving it is all a resume needs)."""
    state = journal.load(run_id)
    if not any(isinstance(e.command, AwaitResume) for e in state.pending):
        return None
    return answer(
        journal,
        run_id,
        clock,
        (AwaitResume,),
        lambda e, at: Resumed(at=at, effect_id=e.id, by=by),
    )


def unblock(journal: Ledger, run_id: RunId, clock: Clock, *, by: str, note: str = "") -> Done:
    return answer(
        journal,
        run_id,
        clock,
        (AwaitUnblock,),
        lambda e, at: Unblocked(at=at, effect_id=e.id, by=by, note=note),
    )


def decide(
    journal: Ledger,
    run_id: RunId,
    clock: Clock,
    *,
    by: str,
    decision: Decision,
    feedback: str = "",
    publish: PublishMode | None = None,
    default_publish: PublishMode = PublishMode.LOCAL,
) -> Done:
    """Approve or send back whichever gate is pending: the plan, or the release. An
    approved release is published as ``publish`` says, else as ``default_publish``
    (ADR-018). Only a release has anything to publish, so naming a mode for a plan, or
    for a rejection, is refused."""

    def make(effect: Effect, at: datetime) -> Completion:
        release = isinstance(effect.command, AwaitReleaseApproval)
        if publish is not None and not (release and decision == "approve"):
            raise ValueError("only an approved release is published: this is not one")
        if decision == "approve":
            if release:
                return ReleaseApproved(
                    at=at, effect_id=effect.id, by=by, publish=publish or default_publish
                )
            return PlanApproved(at=at, effect_id=effect.id, by=by)
        rejected = ReleaseRejected if release else PlanRejected
        return rejected(at=at, effect_id=effect.id, by=by, feedback=feedback or "sent back")

    return answer(journal, run_id, clock, GATES, make)


def abort(journal: Ledger, run_id: RunId, clock: Clock, *, by: str, reason: str) -> Done:
    """Stop the run instead of answering whatever question it is waiting on."""
    return answer(
        journal,
        run_id,
        clock,
        QUESTIONS,
        lambda e, at: HumanAborted(at=at, effect_id=e.id, by=by, reason=reason),
    )


def rule(
    journal: Ledger,
    run_id: RunId,
    clock: Clock,
    *,
    by: str,
    verdicts: Mapping[str, str],
) -> Done:
    allowed = {"upheld", "dismissed", "deferred"}
    if bad := sorted(f"{k}={v}" for k, v in verdicts.items() if v not in allowed):
        raise ValueError(f"{', '.join(bad)}: expected upheld, dismissed or deferred")
    resolutions = tuple(
        Resolution(finding_id=FindingId(k), verdict=Verdict(v)) for k, v in sorted(verdicts.items())
    )
    return answer(
        journal,
        run_id,
        clock,
        (AwaitHumanRuling,),
        lambda e, at: HumanRuled(at=at, effect_id=e.id, by=by, resolutions=resolutions),
    )
