"""Shared by every command group: the ``msa`` app and its ``--config`` option, the
settings and the journal, output, and driving a run (the model client seams tests
replace live here: ``_client`` and ``_live_client``)."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Coroutine
from pathlib import Path
from typing import Annotated, Any

import typer
from pydantic import ValidationError

from msa.config import (
    DEFAULT_CONFIG,
    ConfigError,
    JournalConfig,
    MsaConfig,
    load_config,
    parse_efforts,
)
from msa.core import RunState, Step
from msa.core.effects import AwaitResume
from msa.core.events import AnyEvent
from msa.core.ids import RunId
from msa.core.values import Limits
from msa.llm.anthropic_client import AnthropicMessages
from msa.llm.cassette import CassetteClient
from msa.llm.client import MessagesClient
from msa.llm.store import SqliteResponseStore
from msa.observability import tracing
from msa.runtime import live
from msa.runtime.clock import LogicalClock, SystemClock
from msa.runtime.interpreter import Interpreter, Observer
from msa.runtime.journal import JournalError, SqlJournal, open_journal
from msa.runtime.live import LiveEnvironment
from msa.runtime.simulation import SimulatedEnvironment, SimulationConfig
from msa.runtime.telemetry import Traced
from msa.tools.sandbox import container_problem

app = typer.Typer(no_args_is_help=True, add_completion=False, help="Multistep coding agent.")


Db = Annotated[
    Path | None,
    typer.Option("--db", envvar="MSA_DB", help="Journal database \\[default: from msa.toml]."),
]


Run = Annotated[str, typer.Argument(help="Run id (see `msa runs`).")]


Quiet = Annotated[bool, typer.Option("--quiet", "-q", help="No per-event timeline.")]


NO_SETTINGS = "write one with `msa config init`"


def _fail(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code=1)


def _amount(value: float | None) -> float | None:
    """An option's amount in dollars. A range check lets NaN through: it compares false."""
    if value is not None and math.isnan(value):
        raise typer.BadParameter("nan is not an amount")
    return value


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise _fail(f"{path} is not UTF-8 text") from exc
    except OSError as exc:
        raise _fail(f"{path} cannot be read: {exc.strerror}") from exc


def _write_text(path: Path, text: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise _fail(f"{path} cannot be written: {exc.strerror}") from exc


def _usd(micros: int) -> str:
    return f"${micros / 1_000_000:,.4f}"


def _outcome_line(state: RunState) -> str:
    if state.outcome is None:
        line = f"{state.run_id}: {state.phase.name} (live, seq {state.seq})"
        paused = next(
            (e.command for e in state.pending if isinstance(e.command, AwaitResume)), None
        )
        if paused is None:
            return line
        why = f": {paused.reason}" if paused.reason else ""
        return f"{line}{why}\ncontinue it with `msa resume {state.run_id}`"
    detail = f" ({state.outcome.detail})" if state.outcome.detail else ""
    return f"{state.run_id}: {state.phase.name}: {state.outcome.reason}{detail}"


class Timeline(Observer):
    """Prints one line per committed transition."""

    def __init__(self) -> None:
        typer.echo(f"{'seq':>5}  {'transition':<38}{'event':<28}issues")

    def after_commit(self, event: AnyEvent, step: Step) -> None:
        edge = step.edge
        source = edge.source.name if edge.source else "START"
        arrow = f"{source} -> {edge.target.name}"
        issued = ", ".join(e.command.kind for e in step.effects) or "-"
        typer.echo(f"{step.state.seq:>5}  {arrow:<37} {edge.event:<28}{issued}")


@app.callback()
def options(
    ctx: typer.Context,
    config: Annotated[
        Path, typer.Option("--config", envvar="MSA_CONFIG", help="Settings file.")
    ] = DEFAULT_CONFIG,
) -> None:
    """Multistep coding agent."""
    ctx.obj = config


def _settings(ctx: typer.Context) -> MsaConfig | None:
    """The loaded settings, or None when the default msa.toml does not exist (built-in
    defaults then apply). A missing file that was named explicitly is an error."""
    path: Path = ctx.obj or DEFAULT_CONFIG
    if not path.exists() and path == DEFAULT_CONFIG:
        return None
    try:
        return load_config(path)
    except ConfigError as exc:
        raise _fail(str(exc)) from exc


def _journal_settings(ctx: typer.Context) -> JournalConfig:
    settings = _settings(ctx)
    return settings.journal if settings else JournalConfig()


def _journal_url(settings: JournalConfig, db: Path | None) -> str | None:
    """The PostgreSQL journal, unless --db names a SQLite file: the command line wins."""
    return None if db else settings.url


def _journal(ctx: typer.Context, db: Path | None) -> SqlJournal:
    settings = _journal_settings(ctx)
    try:
        return open_journal(
            db or settings.path, _journal_url(settings, db), schema=settings.schema_name
        )
    except JournalError as exc:
        raise _fail(str(exc)) from exc


def _live_client(settings: MsaConfig) -> AnthropicMessages:
    client = AnthropicMessages.from_config(settings)
    if not client.has_credentials:  # fail before a run starts, not at its first model call
        raise _fail(
            "no API credentials: set ANTHROPIC_API_KEY, or configure an ant profile "
            "(--replay runs offline without one)"
        )
    return client


Repo = Annotated[
    Path, typer.Option("--repo", help="Repository root.", file_okay=False, exists=True)
]


Pref = Annotated[
    list[str] | None,
    typer.Option("--pref", help="Run override, <id>=hard|soft|info|off (repeatable)."),
]


def _state_dir(ctx: typer.Context, db: Path | None) -> Path:
    return (db or _journal_settings(ctx).path).resolve().parent


def _drive(rid: RunId, coroutine: Coroutine[Any, Any, RunState]) -> RunState:
    """Run the interpreter. Ctrl-C is a crash as far as the journal is concerned (the
    commit point makes that safe), so the run stays live and resumable."""
    try:
        return asyncio.run(coroutine)
    except KeyboardInterrupt:
        typer.echo(f"\ninterrupted: {rid} is journaled; continue with `msa resume {rid}`", err=True)
        raise typer.Exit(code=130) from None


def _interpreter(
    ctx: typer.Context, journal: SqlJournal, environment: dict[str, Any], *, quiet: bool
) -> Interpreter:
    try:
        config = SimulationConfig.model_validate(environment)
    except ValidationError as exc:
        kind = environment.get("kind", "?")
        raise _fail(f"no executors for environment kind {kind!r} in this milestone") from exc
    return Interpreter(
        journal,
        SimulatedEnvironment(config),
        clock=LogicalClock(),
        observer=Observer() if quiet else Timeline(),
        snapshot_every=_journal_settings(ctx).snapshot_every,
    )


def _client(settings: MsaConfig, environment: LiveEnvironment) -> MessagesClient:
    if environment.cassette_mode == "replay" and environment.cassette is not None:
        return CassetteClient(Path(environment.cassette), mode="replay")
    live = _live_client(settings)
    if environment.cassette_mode == "record" and environment.cassette is not None:
        return CassetteClient(Path(environment.cassette), mode="record", inner=live)
    return live


async def _drive_live(
    settings: MsaConfig,
    journal: SqlJournal,
    environment: LiveEnvironment,
    rid: RunId,
    *,
    quiet: bool,
    limits: Limits | None,
) -> RunState:
    """Start the run with ``limits``, or resume it (``limits`` is None)."""
    if (problem := container_problem(settings.sandbox)) is not None:
        raise _fail(problem)  # fail closed: no repository command would run
    tracing.configure(settings.observability.traces)
    client = _client(settings, environment)
    state_dir = Path(environment.state_dir)
    with SqliteResponseStore(state_dir / "responses.db") as responses:
        interpreter = live.interpreter(
            environment,
            settings,
            run_id=rid,
            journal=journal,
            client=client,
            store=responses,
            clock=SystemClock(),
            observer=Traced(Observer() if quiet else Timeline()),
            on_report=lambda path: typer.echo(f"report: {path}"),
        )
        try:
            if limits is None:
                return await interpreter.resume(rid)
            return await interpreter.start(
                run_id=rid,
                task_digest=environment.task_digest,
                limits=limits,
                environment=environment.model_dump(mode="json"),
            )
        finally:
            close = getattr(client, "aclose", None)
            if close is not None:
                await close()


EffortOption = Annotated[
    list[str] | None,
    typer.Option(
        "--effort",
        metavar="ROLE=EFFORT",
        help="One role's effort for this run, e.g. coder=high (repeatable) \\[default: msa.toml].",
    ),
]


def _with_efforts(settings: MsaConfig | None, effort: list[str] | None, command: str) -> MsaConfig:
    """msa.toml with any --effort applied. The run journals each role's effort
    (``LiveEnvironment.efforts``), so a resume keeps it (README: "Comparing effort levels")."""
    if settings is None:
        raise _fail(f"{command} needs msa.toml: model ids and prices live there; {NO_SETTINGS}")
    try:
        return settings.with_efforts(parse_efforts(effort or ()))
    except ConfigError as exc:
        raise _fail(str(exc)) from exc
