"""A run from start to end: ``msa run``, ``simulate``, ``resume``, ``cancel``,
``pause``, a person's answers (``approve``, ``unblock``, ``rule``), ``publish``, and
reading runs back (``runs``, ``inspect``, ``replay``)."""

from __future__ import annotations

import asyncio
import getpass
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import typer
from pydantic import ValidationError

from msa.cli import common
from msa.cli.common import (
    NO_SETTINGS,
    Db,
    EffortOption,
    Pref,
    Quiet,
    Repo,
    Run,
    _amount,
    _drive,
    _drive_live,
    _fail,
    _interpreter,
    _journal,
    _journal_url,
    _outcome_line,
    _read_text,
    _settings,
    _usd,
    _with_efforts,
    app,
)
from msa.cli.temporal import (
    TemporalFlag,
    _adopt_on_temporal,
    _deliver,
    _driven_by_temporal,
    _start_on_temporal,
)
from msa.config import MAX_BUDGET_USD, LimitsConfig
from msa.core import RunState, TransitionRejected, transition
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
from msa.core.values import Escalation, PlanGate, PublishMode, Resolution, Verdict
from msa.llm.cassette import CassetteMiss, CassetteUnreadable
from msa.llm.store import StoreUnusable
from msa.runtime import publishing, republish
from msa.runtime.artifacts import RunFiles
from msa.runtime.clock import SystemClock
from msa.runtime.intake import secrets_in_task
from msa.runtime.journal import JournalError, PastTheEnd, SqlJournal, UnknownRun, open_journal
from msa.runtime.live import LiveEnvironment
from msa.runtime.simulation import Profile, SimulationConfig, digest

# What a live run reads its model's answers from, when it cannot.
_UNUSABLE = (CassetteMiss, CassetteUnreadable, StoreUnusable)


@app.command(name="run")
def run_task(
    ctx: typer.Context,
    task: Annotated[str | None, typer.Option(help="What to do, in plain words.")] = None,
    task_file: Annotated[
        Path | None,
        typer.Option(help="Read the task from this file.", exists=True, dir_okay=False),
    ] = None,
    repo: Repo = Path("."),
    pref: Pref = None,
    run_id: Annotated[str | None, typer.Option(help="Defaults to run-<random>.")] = None,
    budget_usd: Annotated[
        float | None,
        typer.Option(
            min=0.000001, max=MAX_BUDGET_USD, callback=_amount, help="\\[default: msa.toml]"
        ),
    ] = None,
    record: Annotated[
        Path | None,
        typer.Option(
            "--record", help="Also write every exchange to this cassette.", dir_okay=False
        ),
    ] = None,
    replay: Annotated[
        Path | None,
        typer.Option(
            "--replay", help="Answer from this cassette, offline.", exists=True, dir_okay=False
        ),
    ] = None,
    effort: EffortOption = None,
    quiet: Quiet = False,
    db: Db = None,
    temporal: TemporalFlag = False,
) -> None:
    """Turn a task into a reviewed, tested, verified change to a git repository.

    Every stage of the workflow runs (`msa fsm diagram`), and a person approves the release
    before it is published to a local branch. The repository's checkout is never modified:
    the work happens in worktrees under the state directory."""
    if (task is None) == (task_file is None):
        raise _fail("give exactly one of --task and --task-file")
    if record is not None and replay is not None:
        raise _fail("--record and --replay cannot be combined")
    settings = _with_efforts(_settings(ctx), effort, "msa run")
    if task_file is not None:
        task = _read_text(task_file)
    text = task or ""
    if not text.strip():
        raise _fail("the task is empty")
    if problem := secrets_in_task(text):
        raise _fail(problem)  # before anything is journaled: the journal keeps the task
    overrides: dict[str, Any] = {}
    if budget_usd is not None:
        overrides["budget_usd_micros"] = round(budget_usd * 1_000_000)
    limits = settings.limits.to_limits(**overrides)
    journal_path = (db or settings.journal.path).resolve()
    cassette = record or replay
    environment = LiveEnvironment(
        repo=str(repo.resolve()),
        state_dir=str(journal_path.parent),
        task=text,
        overrides=tuple(pref or ()),
        cassette=str(cassette.resolve()) if cassette else None,
        cassette_mode="record" if record else "replay" if replay else None,
        efforts=settings.models.efforts(),
    )
    rid = RunId(run_id or f"run-{uuid.uuid4().hex[:8]}")
    if temporal:
        if record is not None:
            raise _fail("--record needs one process to see the whole run: drop --temporal")
        live = environment.model_dump(mode="json")
        _start_on_temporal(ctx, rid, environment.task_digest, limits, live, clock="system")
        return
    if replay is None:  # no credentials: stop before the journal is even created
        asyncio.run(common._live_client(settings).aclose())
    url, schema = _journal_url(settings.journal, db), settings.journal.schema_name
    try:
        with open_journal(journal_path, url, schema=schema) as journal:
            state = _drive(
                rid,
                _drive_live(settings, journal, environment, rid, quiet=quiet, limits=limits),
            )
    except (JournalError, ValidationError, *_UNUSABLE) as exc:
        raise _fail(str(exc)) from exc
    typer.echo(_outcome_line(state))


@app.command()
def simulate(
    ctx: typer.Context,
    seed: Annotated[int, typer.Option(help="Seed for the simulated environment.")] = 0,
    profile: Annotated[Profile, typer.Option(help="happy: always succeed; mixed: anything.")] = (
        Profile.MIXED
    ),
    run_id: Annotated[str | None, typer.Option(help="Defaults to sim-<seed>-<random>.")] = None,
    plan_gate: Annotated[PlanGate | None, typer.Option(help="\\[default: msa.toml]")] = None,
    escalation: Annotated[Escalation | None, typer.Option(help="\\[default: msa.toml]")] = None,
    budget_usd: Annotated[
        float | None,
        typer.Option(
            min=0.000001, max=MAX_BUDGET_USD, callback=_amount, help="\\[default: msa.toml]"
        ),
    ] = None,
    quiet: Quiet = False,
    db: Db = None,
    temporal: TemporalFlag = False,
) -> None:
    """Drive a full run against simulated (stub) executors and journal every event."""
    config = SimulationConfig(seed=seed, profile=profile)
    rid = RunId(run_id or f"sim-{seed}-{uuid.uuid4().hex[:6]}")
    settings = _settings(ctx)
    overrides: dict[str, Any] = {
        key: value
        for key, value in (("plan_gate", plan_gate), ("escalation", escalation))
        if value is not None
    }
    if budget_usd is not None:
        overrides["budget_usd_micros"] = round(budget_usd * 1_000_000)
    limits = (settings.limits if settings else LimitsConfig()).to_limits(**overrides)
    environment = config.model_dump(mode="json")
    if temporal:
        _start_on_temporal(ctx, rid, digest(rid), limits, environment, clock="logical")
        return
    with _journal(ctx, db) as journal:
        interpreter = _interpreter(ctx, journal, environment, quiet=quiet)
        try:
            state = _drive(
                rid,
                interpreter.start(
                    run_id=rid, task_digest=digest(rid), limits=limits, environment=environment
                ),
            )
        except (JournalError, ValidationError) as exc:
            raise _fail(str(exc)) from exc
    typer.echo(_outcome_line(state))


@app.command()
def resume(
    ctx: typer.Context,
    run_id: Run,
    db: Db = None,
    quiet: Quiet = False,
    by: By = None,
    temporal: TemporalFlag = False,
) -> None:
    """Continue a run from its journal; a paused run continues where it paused. Completed
    effects are never re-executed. With --temporal, a workflow takes the run over."""
    rid = RunId(run_id)
    with _journal(ctx, db) as journal:
        try:
            state = journal.load(rid)
            paused = next((e for e in state.pending if isinstance(e.command, AwaitResume)), None)
            if paused is not None:
                event = Resumed(at=SystemClock().stamp(state), effect_id=paused.id, by=_person(by))
                if _deliver(ctx, journal, rid, event, transition(state, event).state):
                    return  # its workflow drives it
            elif _driven_by_temporal(ctx, rid):
                raise _fail(
                    f"run {rid} is driven by Temporal: answer it (msa approve, rule, unblock) "
                    "or cancel it; it cannot also be driven here"
                )
            environment = journal.environment(rid)
            if temporal:
                _adopt_on_temporal(ctx, rid, environment)
                return
            if environment.get("kind") == "live":
                state = _resume_live(ctx, journal, environment, rid, quiet=quiet)
            else:
                interpreter = _interpreter(ctx, journal, environment, quiet=quiet)
                state = _drive(rid, interpreter.resume(rid))
        except TransitionRejected as exc:
            raise _fail(f"cannot resume: {exc.detail}") from exc
        except JournalError as exc:
            raise _fail(str(exc)) from exc
    typer.echo(_outcome_line(state))


def _resume_live(
    ctx: typer.Context,
    journal: SqlJournal,
    environment: dict[str, Any],
    rid: RunId,
    *,
    quiet: bool,
) -> RunState:
    settings = _settings(ctx)
    if settings is None:
        raise _fail(
            f"resuming a live run needs msa.toml: model ids and prices live there; {NO_SETTINGS}"
        )
    try:
        live_environment = LiveEnvironment.model_validate(environment)
    except ValidationError as exc:
        raise _fail(f"run {rid} has an unreadable environment: {exc}") from exc
    if live_environment.cassette_mode == "record":
        raise _fail(
            "a run that was recording a cassette cannot be resumed: the cassette would hold "
            "only the resumed half. Record it again from the start."
        )
    try:
        return _drive(
            rid, _drive_live(settings, journal, live_environment, rid, quiet=quiet, limits=None)
        )
    except _UNUSABLE as exc:
        raise _fail(str(exc)) from exc


@app.command()
def cancel(
    ctx: typer.Context,
    run_id: Run,
    reason: Annotated[str, typer.Option()] = "cancelled by operator",
    db: Db = None,
) -> None:
    """Journal a cancellation. A process still driving the run stops within a second or so."""
    rid = RunId(run_id)
    with _journal(ctx, db) as journal:
        try:
            state = journal.load(rid)
            event = CancelRequested(at=SystemClock().stamp(state), reason=reason)
            step = transition(state, event)
            _deliver(ctx, journal, rid, event, step.state)
        except TransitionRejected as exc:
            raise _fail(f"cannot cancel: {exc.detail}") from exc
        except JournalError as exc:  # includes JournalConflict: another writer moved first
            raise _fail(str(exc)) from exc
    typer.echo(_outcome_line(step.state))


@app.command()
def pause(
    ctx: typer.Context,
    run_id: Run,
    reason: Annotated[str, typer.Option()] = "paused by operator",
    by: By = None,
    db: Db = None,
) -> None:
    """Pause a run: a process still driving it stops within a second or so, and the clock
    stops. `msa resume` continues the interrupted step where it was, and nothing already
    paid for is bought again. A run already waiting on a person cannot be paused: answer it
    or cancel it."""
    rid = RunId(run_id)
    with _journal(ctx, db) as journal:
        try:
            state = journal.load(rid)
            event = PauseRequested(
                at=SystemClock().stamp(state), by=_person(by), reason=reason, keeps_effects=True
            )
            step = transition(state, event)
            _deliver(ctx, journal, rid, event, step.state)
        except TransitionRejected as exc:
            raise _fail(f"cannot pause: {exc.detail}") from exc
        except JournalError as exc:
            raise _fail(str(exc)) from exc
    typer.echo(_outcome_line(step.state))


# ---------- a person's answer: a plan, a ruling, a release, a block (ADR-014, ADR-015)


Resume = Annotated[
    bool, typer.Option("--resume/--no-resume", help="Carry on with the run once answered.")
]


By = Annotated[
    str | None,
    typer.Option(
        "--by",
        envvar="MSA_BY",
        help="Who is answering, for the audit trail. \\[default: your login]",
    ),
]


def _person(by: str | None) -> str:
    """The person answering. Agents cannot answer: the core refuses any `agent:` name."""
    if by is None:
        try:
            by = getpass.getuser()
        except OSError:  # no login name in this environment (a container, say)
            raise _fail("cannot tell who you are: pass --by or set MSA_BY") from None
    name = by.strip()
    if not name or name.startswith("agent:"):
        raise _fail(f"{name or 'nobody'!r} cannot answer: only a person can")
    return name


def _answer(
    ctx: typer.Context,
    rid: RunId,
    db: Path | None,
    command_types: tuple[type[Command], ...],
    answer: Callable[[RunState, Effect], Completion],
    *,
    resume: bool,
    quiet: bool,
) -> None:
    """Journal a person's answer to the effect the run is parked on, then resume it."""
    with _journal(ctx, db) as journal:
        try:
            state = journal.load(rid)
            effect = next((e for e in state.pending if isinstance(e.command, command_types)), None)
            if effect is None:
                waiting = ", ".join(e.command.kind for e in state.pending) or "nothing"
                wanted = " or ".join(t.model_fields["kind"].default for t in command_types)
                raise _fail(
                    f"run {rid} is not waiting for {wanted}: "
                    f"it is {state.phase.name}, waiting for {waiting}"
                )
            event = answer(state, effect)
            step = transition(state, event)
            sent = _deliver(ctx, journal, rid, event, step.state)
            environment = journal.environment(rid)
            if isinstance(event, HumanRuled) and environment.get("kind") == "live":
                files = RunFiles.for_run(Path(str(environment["state_dir"])), rid)
                for r in event.resolutions:
                    files.record(
                        "arbitration.jsonl",
                        {
                            "effect": effect.id,
                            "finding": r.finding_id,
                            "rung": "human",
                            "verdict": r.verdict.value,
                            "detail": "ruled by a person",
                        },
                    )
            typer.echo(_outcome_line(step.state))
            if resume and not sent and not step.state.is_terminal:  # a workflow drives it
                if environment.get("kind") == "live":
                    state = _resume_live(ctx, journal, environment, rid, quiet=quiet)
                else:
                    interpreter = _interpreter(ctx, journal, environment, quiet=quiet)
                    state = _drive(rid, interpreter.resume(rid))
                typer.echo(_outcome_line(state))
        except TransitionRejected as exc:
            raise _fail(f"answer refused: {exc.detail}") from exc
        except JournalError as exc:
            raise _fail(str(exc)) from exc


@app.command()
def approve(
    ctx: typer.Context,
    run_id: Run,
    reject: Annotated[str | None, typer.Option(help="Send it back with this feedback.")] = None,
    abort: Annotated[str | None, typer.Option(help="Stop the run, for this reason.")] = None,
    publish: Annotated[
        PublishMode | None,
        typer.Option(
            help="For a release: local (the branch only), push, or pr (push and open a "
            "pull request) \\[default: \\[publish].mode, else local]."
        ),
    ] = None,
    by: By = None,
    db: Db = None,
    quiet: Quiet = False,
    resume: Resume = True,
) -> None:
    """Answer a plan gate or a release: approve it, send it back, or stop the run. An
    approved release is committed to a local branch, then pushed, or pushed with a pull
    request opened, as --publish or \\[publish].mode says (ADR-018)."""
    if reject is not None and abort is not None:
        raise _fail("--reject and --abort are alternatives")
    if publish is not None and (reject is not None or abort is not None):
        raise _fail("--publish is for an approval, not with --reject or --abort")
    person = _person(by)
    settings = _settings(ctx)
    mode = publish or (settings.publish.mode if settings else PublishMode.LOCAL)

    def answer(state: RunState, effect: Effect) -> Completion:
        at = SystemClock().stamp(state)
        release = isinstance(effect.command, AwaitReleaseApproval)
        if abort is not None:
            return HumanAborted(at=at, effect_id=effect.id, by=person, reason=abort)
        if reject is not None:
            rejected = ReleaseRejected if release else PlanRejected
            return rejected(at=at, effect_id=effect.id, by=person, feedback=reject)
        if release:
            return ReleaseApproved(at=at, effect_id=effect.id, by=person, publish=mode)
        if publish is not None:
            raise _fail(f"--publish is for a release: run {run_id} is waiting on its plan")
        return PlanApproved(at=at, effect_id=effect.id, by=person)

    gates = (AwaitPlanApproval, AwaitReleaseApproval)
    _answer(ctx, RunId(run_id), db, gates, answer, resume=resume, quiet=quiet)


@app.command()
def unblock(
    ctx: typer.Context,
    run_id: Run,
    note: Annotated[str, typer.Option(help="What you fixed, for the audit trail.")] = "",
    abort: Annotated[str | None, typer.Option(help="Stop the run, for this reason.")] = None,
    by: By = None,
    db: Db = None,
    quiet: Quiet = False,
    resume: Resume = True,
) -> None:
    """Rerun a stage that blocked on the environment, once you have fixed it (see
    question.md in the run directory), or stop the run."""
    person = _person(by)

    def answer(state: RunState, effect: Effect) -> Completion:
        at = SystemClock().stamp(state)
        if abort is not None:
            return HumanAborted(at=at, effect_id=effect.id, by=person, reason=abort)
        return Unblocked(at=at, effect_id=effect.id, by=person, note=note)

    _answer(ctx, RunId(run_id), db, (AwaitUnblock,), answer, resume=resume, quiet=quiet)


@app.command()
def rule(
    ctx: typer.Context,
    run_id: Run,
    verdicts: Annotated[
        list[str] | None,
        typer.Argument(
            help="FINDING=VERDICT for every disputed finding: upheld, dismissed or deferred."
        ),
    ] = None,
    abort: Annotated[str | None, typer.Option(help="Stop the run, for this reason.")] = None,
    by: By = None,
    db: Db = None,
    quiet: Quiet = False,
    resume: Resume = True,
) -> None:
    """Rule on the findings a run is waiting on (see question.md in its run directory)."""
    if abort is not None and verdicts:
        raise _fail("rule on the findings or --abort, not both")
    if abort is None and not verdicts:
        raise _fail("give FINDING=VERDICT for every disputed finding, or --abort")
    resolutions = []
    for item in verdicts or []:
        finding_id, sep, verdict = item.partition("=")
        if not sep or verdict not in {"upheld", "dismissed", "deferred"}:
            raise _fail(f"{item!r}: expected FINDING=upheld|dismissed|deferred")
        resolutions.append(Resolution(finding_id=FindingId(finding_id), verdict=Verdict(verdict)))

    person = _person(by)

    def answer(state: RunState, effect: Effect) -> Completion:
        at = SystemClock().stamp(state)
        if abort is not None:
            return HumanAborted(at=at, effect_id=effect.id, by=person, reason=abort)
        return HumanRuled(at=at, effect_id=effect.id, by=person, resolutions=tuple(resolutions))

    _answer(ctx, RunId(run_id), db, (AwaitHumanRuling,), answer, resume=resume, quiet=quiet)


@app.command(name="publish")
def publish_again(
    ctx: typer.Context,
    run_id: Run,
    db: Db = None,
    by: By = None,
) -> None:
    """Publish an approved run's release again, as its approval asked: push it, and open its
    pull request. For a push or pull request that failed; it does nothing once the latest
    attempt has succeeded. Each attempt is journaled (ADR-024)."""
    person = _person(by)
    rid = RunId(run_id)
    with _journal(ctx, db) as journal:
        try:
            # The run's own reason first: no settings could publish a simulated run.
            environment = republish.live_environment(journal, rid)
            state = journal.load(rid)
            if why := republish.problem(state):
                raise republish.CannotPublish(why)
            settings = _settings(ctx)
            if settings is None:
                raise _fail(f"msa publish needs msa.toml: [publish] lives there; {NO_SETTINGS}")
            files = RunFiles.for_run(Path(environment.state_dir), rid)
            done = asyncio.run(
                republish.republish(
                    journal,
                    state,
                    settings,
                    files=files,
                    repo=Path(environment.repo),
                    by=person,
                )
            )
        except (UnknownRun, republish.CannotPublish) as exc:
            raise _fail(str(exc)) from exc
    shown = publishing.describe(done.publication)
    typer.echo(f"{rid}: {shown}" + ("" if done.attempted else " (already published)"))
    if done.publication.error is not None:
        raise typer.Exit(1)


@app.command(name="runs")
def list_runs(ctx: typer.Context, db: Db = None) -> None:
    """List journaled runs, newest first."""
    with _journal(ctx, db) as journal:
        summaries = journal.runs()
    if not summaries:
        typer.echo("no runs")
        return
    typer.echo(f"{'run':<24}{'phase':<16}{'seq':>5}  {'outcome':<22}environment")
    for run in summaries:
        outcome = run.outcome["reason"] if run.outcome else "-"
        env = ", ".join(f"{k}={v}" for k, v in sorted(run.environment.items()))
        typer.echo(f"{run.run_id:<24}{run.phase.upper():<16}{run.head_seq:>5}  {outcome:<22}{env}")


@app.command()
def inspect(
    ctx: typer.Context,
    run_id: Run,
    at: Annotated[int | None, typer.Option(min=1, help="Show the state after this event.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print the full state as JSON.")] = False,
    db: Db = None,
) -> None:
    """Show a run's state, now or as of any past event (time travel)."""
    with _journal(ctx, db) as journal:
        try:
            state = journal.load(RunId(run_id), upto=at)
        except PastTheEnd as exc:
            events = f"{exc.head} event{'' if exc.head == 1 else 's'}"
            raise _fail(f"{run_id} has {events}; --at {exc.seq} is past the end") from exc
        except JournalError as exc:
            raise _fail(str(exc)) from exc
    if as_json:
        typer.echo(state.model_dump_json(indent=2))
        return
    lim, ledger = state.limits, state.ledger
    rows = [
        ("run", _outcome_line(state)),
        ("seq", str(state.seq)),
        ("base", state.base_tree or "-"),
        ("head", state.head_tree or "-"),
        ("plan", state.plan.id if state.plan else "-"),
        (
            "budget",
            f"spent {_usd(ledger.spent.usd_micros)}, reserved {_usd(ledger.reserved_usd_micros)}"
            f" of {_usd(ledger.limit_usd_micros)}"
            f" ({ledger.spent.input_tokens:,} in / {ledger.spent.output_tokens:,} out tokens)",
        ),
        (
            "counters",
            f"replans {state.replans}/{lim.max_replans}, revisions {state.revisions}/"
            f"{lim.max_revisions}, round {state.negotiation_round}/{lim.max_negotiation_rounds}",
        ),
        (
            "findings",
            ", ".join(f"{f.id}[{f.severity}:{f.status}]" for f in state.findings) or "-",
        ),
        ("pending", ", ".join(f"{e.id} {e.command.kind}" for e in state.pending) or "-"),
    ]
    for label, value in rows:
        typer.echo(f"{label:<10}{value}")


@app.command()
def replay(ctx: typer.Context, run_id: Run, db: Db = None) -> None:
    """Re-fold the whole journal from scratch and check every snapshot against it."""
    with _journal(ctx, db) as journal:
        try:
            result = journal.verify(RunId(run_id))
        except JournalError as exc:
            raise _fail(str(exc)) from exc
    for divergence in result.divergences:
        typer.echo(f"divergence: {divergence}", err=True)
    if not result.ok:
        raise typer.Exit(code=1)
    typer.echo(
        f"ok: {result.events} events replay deterministically; "
        f"{result.snapshots_checked} snapshot(s) match"
    )
