"""Command-line entry point: ``msa``."""

from __future__ import annotations

import asyncio
import getpass
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import typer
import uvicorn
from pydantic import ValidationError

from msa import __version__
from msa.config import (
    DEFAULT_CONFIG,
    ConfigError,
    JournalConfig,
    LimitsConfig,
    MsaConfig,
    Role,
    SandboxConfig,
    ServiceConfig,
    TemporalConfig,
    json_schema,
    load_config,
    parse_efforts,
)
from msa.core import RunState, Step, TransitionRejected, transition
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
    AnyEvent,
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
from msa.core.graph import analyze, render_markdown
from msa.core.ids import Digest, FindingId, RunId
from msa.core.transitions import TABLE
from msa.core.values import (
    Escalation,
    Limits,
    Phase,
    PlanGate,
    PublishMode,
    Resolution,
    Verdict,
)
from msa.evals import corpus as eval_corpus
from msa.evals import report as eval_report
from msa.evals import runner as eval_runner
from msa.evals import validity as eval_validity
from msa.llm.anthropic_client import AnthropicMessages
from msa.llm.cassette import CassetteClient, CassetteMiss
from msa.llm.client import MessagesClient
from msa.llm.gateway import InvocationError
from msa.llm.ping import TOKEN, PingReport, ping
from msa.llm.store import SqliteResponseStore
from msa.observability import tracing
from msa.runtime import live
from msa.runtime.artifacts import RunFiles
from msa.runtime.checks import CheckError, CheckFinding, run_checks
from msa.runtime.clock import LogicalClock, SystemClock
from msa.runtime.intake import secrets_in_task
from msa.runtime.interpreter import Interpreter, Observer
from msa.runtime.journal import JournalError, PastTheEnd, SqlJournal, open_journal
from msa.runtime.live import LiveEnvironment
from msa.runtime.simulation import (
    Profile,
    SimulatedEnvironment,
    SimulationConfig,
    digest,
)
from msa.runtime.telemetry import Traced
from msa.service.app import Settings as ServiceSettings
from msa.service.app import create_app, default_factory
from msa.service.tokens import Role as TokenRole
from msa.service.tokens import TokenError, TokenStore

if TYPE_CHECKING:
    from temporalio.client import Client
from msa.skills import policy, registry
from msa.skills.preferences import Preference, PreferenceError, Resolved, Scope, store
from msa.skills.preferences.lint import lint
from msa.skills.preferences.resolve import Layer, resolve
from msa.skills.preferences.schema import FIELDS, Examples, RegexCheck, RuffCheck
from msa.tools.errors import ToolError
from msa.tools.paths import Root
from msa.tools.sandbox import LocalSandbox, container_problem, make_sandbox

app = typer.Typer(no_args_is_help=True, add_completion=False, help="Multistep coding agent.")
fsm_app = typer.Typer(no_args_is_help=True, help="Inspect the orchestrator state machine.")
config_app = typer.Typer(no_args_is_help=True, help="Validate msa.toml and export its schema.")
llm_app = typer.Typer(no_args_is_help=True, help="Check and record the model API connection.")
prefs_app = typer.Typer(no_args_is_help=True, help="Inspect, check and change coding preferences.")
skills_app = typer.Typer(no_args_is_help=True, help="Manage versioned skills for the roles.")
tokens_app = typer.Typer(no_args_is_help=True, help="Issue and revoke API tokens.")
policy_app = typer.Typer(no_args_is_help=True, help="Show the security policy.")
eval_app = typer.Typer(
    no_args_is_help=True, help="Measure each part of the system on the task corpus."
)
app.add_typer(fsm_app, name="fsm")
app.add_typer(config_app, name="config")
app.add_typer(llm_app, name="llm")
app.add_typer(prefs_app, name="prefs")
app.add_typer(skills_app, name="skills")
app.add_typer(tokens_app, name="tokens")
app.add_typer(policy_app, name="policy")
app.add_typer(eval_app, name="eval")

Db = Annotated[
    Path | None,
    typer.Option("--db", envvar="MSA_DB", help="Journal database [default: from msa.toml]."),
]
Run = Annotated[str, typer.Argument(help="Run id (see `msa runs`).")]
Quiet = Annotated[bool, typer.Option("--quiet", "-q", help="No per-event timeline.")]


def _fail(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code=1)


def _usd(micros: int) -> str:
    return f"${micros / 1_000_000:,.4f}"


def _outcome_line(state: RunState) -> str:
    if state.outcome is None:
        return f"{state.run_id}: {state.phase.name} (live, seq {state.seq})"
    detail = f" ({state.outcome.detail})" if state.outcome.detail else ""
    return f"{state.run_id}: {state.phase.name}: {state.outcome.reason}{detail}"


class Timeline(Observer):
    """Prints one line per committed transition."""

    def __init__(self) -> None:
        typer.echo(f"{'seq':>5}  {'transition':<34}{'event':<28}issues")

    def after_commit(self, event: AnyEvent, step: Step) -> None:
        edge = step.edge
        source = edge.source.name if edge.source else "START"
        arrow = f"{source} -> {edge.target.name}"
        issued = ", ".join(e.command.kind for e in step.effects) or "-"
        typer.echo(f"{step.state.seq:>5}  {arrow:<34}{edge.event:<28}{issued}")


# ---------- Temporal (ADR-017)

TemporalFlag = Annotated[
    bool,
    typer.Option(
        "--temporal", help="Drive the run on Temporal ([temporal] in msa.toml): `msa worker`."
    ),
]


def _temporal(ctx: typer.Context) -> TemporalConfig | None:
    """The Temporal settings, when an address is configured."""
    settings = _settings(ctx)
    config = settings.temporal if settings else None
    return config if config is not None and config.address else None


def _temporal_needed(ctx: typer.Context) -> TemporalConfig:
    config = _temporal(ctx)
    if config is None:
        raise _fail("set [temporal].address in msa.toml to drive runs with Temporal")
    return config


def _on_temporal[T](config: TemporalConfig, work: Callable[[Client], Awaitable[T]]) -> T:
    """Run ``work`` with a client of the configured Temporal."""
    temporal = _temporal_module()

    async def connected() -> T:
        assert config.address is not None
        return await work(await temporal.connect(config.address, config.namespace))

    try:
        return asyncio.run(connected())
    except RuntimeError as exc:  # temporalio reports a failed connection this way
        raise _fail(f"cannot reach Temporal at {config.address}: {exc}") from exc


def _temporal_module() -> Any:
    """msa.runtime.temporal.client, imported only when Temporal is used: temporalio is an
    optional dependency."""
    try:
        from msa.runtime.temporal import client  # noqa: PLC0415
    except ImportError as exc:
        raise _fail("Temporal needs the extra: pip install 'multistep-agent[temporal]'") from exc
    return client


def _driven_by_temporal(ctx: typer.Context, rid: RunId) -> bool:
    config = _temporal(ctx)
    if config is None:
        return False
    temporal = _temporal_module()
    return bool(_on_temporal(config, lambda client: temporal.driving(client, rid)))


def _deliver(
    ctx: typer.Context, journal: SqlJournal, rid: RunId, event: EventBase, state: RunState
) -> bool:
    """Journal ``event``, which leads to ``state``; or, when a Temporal workflow drives the
    run, send it to the workflow as a signal: the workflow folds it through the core and
    journals it. True when sent. Either way the core has already accepted it."""
    if _driven_by_temporal(ctx, rid):
        config = _temporal_needed(ctx)
        temporal = _temporal_module()
        _on_temporal(config, lambda client: temporal.send(client, rid, event))
        typer.echo(f"sent to the run's Temporal workflow ({temporal.workflow_id(rid)})")
        return True
    journal.append(event, state, snapshot=True)
    return False


def _start_on_temporal(
    ctx: typer.Context,
    rid: RunId,
    task_digest: Digest,
    limits: Limits,
    environment: dict[str, Any],
    *,
    clock: str,
) -> None:
    config = _temporal_needed(ctx)
    temporal = _temporal_module()
    snapshot_every = _journal_settings(ctx).snapshot_every

    async def start(client: Client) -> None:
        await temporal.start_run(
            client,
            rid,
            task_digest=task_digest,
            limits=limits,
            environment=environment,
            clock=clock,
            snapshot_every=snapshot_every,
            task_queue=config.task_queue,
        )

    _on_temporal(config, start)
    typer.echo(
        f"{rid}: started on Temporal ({temporal.workflow_id(rid)}, task queue "
        f"{config.task_queue}); `msa worker` drives it, `msa inspect {rid}` follows it"
    )


def _adopt_on_temporal(ctx: typer.Context, rid: RunId, environment: dict[str, Any]) -> None:
    config = _temporal_needed(ctx)
    temporal = _temporal_module()
    clock = "logical" if environment.get("kind") == "simulation" else "system"
    snapshot_every = _journal_settings(ctx).snapshot_every
    _on_temporal(
        config,
        lambda client: temporal.adopt_run(
            client,
            rid,
            clock=clock,
            snapshot_every=snapshot_every,
            task_queue=config.task_queue,
        ),
    )
    typer.echo(f"{rid}: handed to Temporal ({temporal.workflow_id(rid)})")


@app.command()
def worker(ctx: typer.Context, repo: Repo = Path("."), db: Db = None) -> None:
    """Drive runs on Temporal: host their workflows and execute their effects, journaling
    every event to this state directory's journal ([temporal] in msa.toml)."""
    config = _temporal_needed(ctx)
    temporal = _temporal_module()
    journal = _journal_settings(ctx)
    service = ServiceSettings(
        repo=repo.resolve(),
        state_dir=_state_dir(ctx, db),
        config=_settings(ctx),
        journal_url=_journal_url(journal, db),
        journal_schema=journal.schema_name,
    )

    async def serve(client: Client) -> None:
        typer.echo(f"worker on {config.address}, task queue {config.task_queue}", err=True)
        await temporal.worker(
            client,
            journal=service.open_journal,
            factory=default_factory(service),
            task_queue=config.task_queue,
        ).run()

    _on_temporal(config, serve)


# ---------- configuration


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


@config_app.command(name="check")
def config_check(ctx: typer.Context) -> None:
    """Validate the settings file and summarize what it configures."""
    path: Path = ctx.obj or DEFAULT_CONFIG
    try:
        settings = load_config(path)
    except ConfigError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"ok: {path}")
    for role in Role:
        price = settings.pricing_for(role)
        model, effort = settings.models.model_for(role), settings.models.effort_for(role)
        typer.echo(
            f"  {role:<9}{model:<20}effort {effort:<7}"
            f"${price.input:.2f} in / ${price.output:.2f} out per MTok"
        )
    lim, journal = settings.limits, settings.journal
    typer.echo(
        f"  limits   ${lim.budget_usd:.2f} and {lim.wall_clock_minutes} min per run, "
        f"{lim.max_replans} replans, {lim.max_revisions} revisions, "
        f"{lim.max_negotiation_rounds} rounds, plan gate {lim.plan_gate}, "
        f"escalation {lim.escalation}"
    )
    where = f"{journal.url} (PostgreSQL)" if journal.url else str(journal.path)
    typer.echo(f"  journal  {where} (snapshot every {journal.snapshot_every} events)")


@config_app.command(name="schema")
def config_schema(
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="Write to this file instead of stdout.")
    ] = None,
) -> None:
    """Print the JSON Schema of msa.toml (committed as schemas/msa.schema.json)."""
    text = json_schema()
    if output is None:
        typer.echo(text, nl=False)
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8")
    typer.echo(f"wrote {output}")


# ---------- model API


def _live_client(settings: MsaConfig) -> AnthropicMessages:
    return AnthropicMessages.from_config(settings)


async def _ping(settings: MsaConfig, record: Path | None, replay: Path | None) -> PingReport:
    if replay is not None:
        return await ping(CassetteClient(replay, mode="replay"), settings)
    live = _live_client(settings)
    client: MessagesClient = (
        live if record is None else CassetteClient(record, mode="record", inner=live)
    )
    try:
        return await ping(client, settings)
    finally:
        await live.aclose()


@llm_app.command(name="ping")
def llm_ping(
    ctx: typer.Context,
    record: Annotated[
        Path | None,
        typer.Option("--record", help="Also write the exchange to this cassette.", dir_okay=False),
    ] = None,
    replay: Annotated[
        Path | None,
        typer.Option(
            "--replay", help="Answer from this cassette, offline.", exists=True, dir_okay=False
        ),
    ] = None,
) -> None:
    """A two-turn tool round trip against the API: proves the key, model id, betas,
    strict schemas and the append-only transcript, for well under a cent."""
    if record is not None and replay is not None:
        raise _fail("--record and --replay cannot be combined")
    settings = _settings(ctx)
    if settings is None:
        raise _fail("msa llm ping needs msa.toml: model ids and prices live there")
    try:
        report = asyncio.run(_ping(settings, record, replay))
    except InvocationError as exc:
        raise _fail(f"{exc} (spent {_usd(exc.spend.usd_micros)})") from exc
    except (CassetteMiss, ValueError) as exc:
        raise _fail(str(exc)) from exc
    result = report.result
    source = f"replayed from {replay}" if replay else "live"
    typer.echo(
        f"{'ok' if report.ok else 'FAILED'}: {', '.join(report.models)} answered "
        f"{result.output.token!r} in {len(result.turns)} turns ({source})"
    )
    for turn in result.turns:
        typer.echo(
            f"  turn {turn.index}  {turn.stop_reason:<9} max_tokens {turn.max_tokens:<6} "
            f"{_usd(turn.spend.usd_micros)}  {turn.spend.input_tokens} in / "
            f"{turn.spend.output_tokens} out, {turn.cache_read_tokens} cached"
            + (f", {turn.retries} retries" if turn.retries else "")
        )
    typer.echo(f"  spent {_usd(result.spend.usd_micros)}")
    if record is not None:
        typer.echo(f"  recorded {record}")
    if not report.ok:
        problem = (
            "the model answered without calling the tool"
            if not report.used_the_tool
            else f"expected token {TOKEN!r}"
        )
        raise _fail(problem)


# ---------- preferences (PLAN §5)

Repo = Annotated[
    Path, typer.Option("--repo", help="Repository root.", file_okay=False, exists=True)
]
Pref = Annotated[
    list[str] | None,
    typer.Option("--pref", help="Run override, <id>=hard|soft|info|off (repeatable)."),
]


def _layers(repo: Path, pref: list[str] | None) -> list[Layer]:
    try:
        return store.load_layers(repo.resolve(), pref or ())
    except PreferenceError as exc:
        raise _fail(str(exc)) from exc


def _resolved(repo: Path, pref: list[str] | None) -> Resolved:
    """The preferences as a run would use them: every layer, then the policy's locks."""
    try:
        return policy.apply(resolve(_layers(repo, pref)), policy.load(repo.resolve()))
    except PreferenceError as exc:
        raise _fail(str(exc)) from exc


def _check_label(p: Preference) -> str:
    if isinstance(p.check, RuffCheck):
        return f"ruff {p.check.rule}"
    if isinstance(p.check, RegexCheck):
        return "regex"
    return "-"


@prefs_app.command(name="list")
def prefs_list(repo: Repo = Path("."), pref: Pref = None) -> None:
    """Every preference after merging the layers, with where each came from."""
    resolved = _resolved(repo, pref)
    width = max((len(p.id) for p in resolved.preferences), default=10)
    for p in resolved.preferences:
        typer.echo(
            f"{p.id:<{width}}  {p.enforcement:<5} {_check_label(p):<10} "
            f"{p.scope.describe():<28} {resolved.origin(p.id)}"
        )


@prefs_app.command(name="show")
def prefs_show(
    preference_id: Annotated[str, typer.Argument(metavar="ID")],
    repo: Repo = Path("."),
    pref: Pref = None,
) -> None:
    """One preference in full, and the layer that set each of its fields."""
    resolved = _resolved(repo, pref)
    found = resolved.get(preference_id)
    if found is None:
        raise _fail(f"no preference {preference_id!r}; see msa prefs list")
    data = found.model_dump(mode="json", exclude_defaults=True)
    origins = resolved.provenance[preference_id]
    typer.echo(preference_id)
    for name in FIELDS:
        if name in data:
            typer.echo(f"  {name:<15}{data[name]!s:<60} [{origins.get(name, 'default')}]")


@prefs_app.command(name="explain")
def prefs_explain(
    ctx: typer.Context,
    target: Annotated[str, typer.Argument(metavar="PATH[:LINE]")],
    repo: Repo = Path("."),
    pref: Pref = None,
) -> None:
    """The preferences that apply to a file and, with a line, what its checks find there."""
    path, _, line_text = target.partition(":")
    line = int(line_text) if line_text.isdigit() else None
    resolved = _resolved(repo, pref)
    applicable = resolved.select([path])
    if not applicable:
        typer.echo(f"{path}: no preference applies")
        return
    typer.echo(f"{path}: {len(applicable)} preference(s) apply")
    for p in applicable:
        typer.echo(f"  {p.id} ({p.enforcement}, {p.scope.describe()}) from {resolved.origin(p.id)}")
    if line is not None:
        findings = [f for f in _run_checks(ctx, repo, resolved, [path]) if f.line == line]
        typer.echo(f"line {line}: " + ("; ".join(f.render() for f in findings) or "no findings"))


@prefs_app.command(name="add")
def prefs_add(
    preference_id: Annotated[str, typer.Argument(metavar="ID")],
    rule: Annotated[str, typer.Option(help="The rule, in one or two sentences.")],
    enforcement: Annotated[str, typer.Option(help="hard, soft or info.")] = "soft",
    language: Annotated[str | None, typer.Option(help="Limit to one language.")] = None,
    path: Annotated[
        list[str] | None, typer.Option("--path", help="Path glob (repeatable).")
    ] = None,
    rationale: Annotated[str | None, typer.Option(help="Why the rule exists.")] = None,
    ruff: Annotated[str | None, typer.Option(help="Enforce with this ruff rule code.")] = None,
    regex: Annotated[str | None, typer.Option(help="Enforce: this pattern must not occur.")] = None,
    good: Annotated[str | None, typer.Option(help="An example that follows the rule.")] = None,
    bad: Annotated[str | None, typer.Option(help="An example that breaks it.")] = None,
    user: Annotated[bool, typer.Option("--user", help="Add to your user layer.")] = False,
    repo: Repo = Path("."),
) -> None:
    """Add a preference to the repo layer (or --user), keeping the file's comments.

    Refused if it would leave the preferences unresolvable (a hard conflict, say)."""
    if ruff is not None and regex is not None:
        raise _fail("--ruff and --regex cannot be combined")
    check: dict[str, str] | None = (
        {"kind": "ruff", "rule": ruff}
        if ruff
        else {"kind": "regex", "pattern": regex}
        if regex
        else None
    )
    try:
        preference = Preference.model_validate(
            {
                "id": preference_id,
                "rule": rule,
                "enforcement": enforcement,
                "scope": Scope.model_validate({"language": language, "paths": path or []}),
                "rationale": rationale,
                "check": check,
                "examples": Examples(good=good, bad=bad) if good or bad else None,
            }
        )
    except ValidationError as exc:
        raise _fail(f"{preference_id}: " + "; ".join(e["msg"] for e in exc.errors())) from exc
    target = store.user_path() if user else repo.resolve() / store.REPO_FILE
    try:
        store.add(target, preference, others=_layers(repo, None), name="user" if user else "repo")
    except PreferenceError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"added {preference_id} to {target}")


@prefs_app.command(name="delete")
def prefs_delete(
    preference_id: Annotated[str, typer.Argument(metavar="ID")],
    user: Annotated[bool, typer.Option("--user", help="Delete from your user layer.")] = False,
    repo: Repo = Path("."),
) -> None:
    """Remove a preference from the repo layer (or --user), keeping the file's comments.

    Refused if the preferences would no longer resolve without it. To switch off a built-in
    preference, add `enforcement: off` for it in a layer instead."""
    target = store.user_path() if user else repo.resolve() / store.REPO_FILE
    try:
        store.delete(
            target, preference_id, others=_layers(repo, None), name="user" if user else "repo"
        )
    except PreferenceError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"deleted {preference_id} from {target}")


@prefs_app.command(name="export")
def prefs_export(
    output: Annotated[Path | None, typer.Option(help="Write here instead of stdout.")] = None,
    repo: Repo = Path("."),
    pref: Pref = None,
) -> None:
    """The resolved preferences, policy locks applied, as one complete layer document."""
    text = store.export(_resolved(repo, pref))
    if output is None:
        typer.echo(text, nl=False)
        return
    output.write_text(text, encoding="utf-8")
    typer.echo(f"wrote {output}")


@prefs_app.command(name="lint")
def prefs_lint(repo: Repo = Path("."), pref: Pref = None) -> None:
    """Problems resolution lets through: unchecked hard rules, checks that miss their examples."""
    findings = lint(_resolved(repo, pref))
    for finding in findings:
        typer.echo(finding.render())
    errors = sum(f.level == "error" for f in findings)
    typer.echo(f"{errors} error(s), {len(findings) - errors} warning(s)")
    if errors:
        raise typer.Exit(code=1)


@prefs_app.command(name="review")
def prefs_review(
    approve: Annotated[
        str | None, typer.Option(help="Apply this proposal to the repo layer.")
    ] = None,
    reject: Annotated[str | None, typer.Option(help="Discard this proposal.")] = None,
    repo: Repo = Path("."),
) -> None:
    """Learned preferences wait in .msa/proposals/ until a human approves them (PLAN §5.5)."""
    root = repo.resolve()
    try:
        pending = {p.preference.id: p for p in store.proposals(root)}
    except PreferenceError as exc:
        raise _fail(str(exc)) from exc
    chosen = approve or reject
    if chosen is None:
        if not pending:
            typer.echo("no proposals")
        for p in pending.values():
            typer.echo(f"{p.preference.id} ({p.preference.enforcement}): {p.preference.rule}")
            typer.echo(f"  why proposed: {p.reason}")
        return
    if approve and reject:
        raise _fail("--approve and --reject cannot be combined")
    if chosen not in pending:
        raise _fail(f"no proposal {chosen!r}; run msa prefs review to list them")
    if reject:
        store.reject(pending[chosen])
        typer.echo(f"rejected {chosen}")
        return
    try:
        store.approve(root, pending[chosen], others=_layers(repo, None))
    except PreferenceError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"approved {chosen} into {root / store.REPO_FILE}")


@prefs_app.command(name="diff-layers")
def prefs_diff_layers(repo: Repo = Path("."), pref: Pref = None) -> None:
    """Which layer sets which field of each preference; later layers win."""
    layers = _layers(repo, pref)
    resolved = _resolved(repo, pref)
    for p in resolved.preferences:
        typer.echo(p.id)
        for layer in layers:
            fields = layer.patches.get(p.id)
            if fields:
                shown = ", ".join(f"{k}={v}" for k, v in sorted(fields.items()) if k != "id")
                typer.echo(f"  {layer.name:<9}{shown}")


@prefs_app.command(name="check")
def prefs_check(
    ctx: typer.Context,
    paths: Annotated[list[str] | None, typer.Argument(help="Files to check; default: all.")] = None,
    repo: Repo = Path("."),
    pref: Pref = None,
) -> None:
    """Run the machine checks (ruff rules, patterns) of the preferences that apply."""
    resolved = _resolved(repo, pref)
    files = paths or _all_files(ctx, repo)
    findings = _run_checks(ctx, repo, resolved, files)
    for finding in findings:
        typer.echo(finding.render())
    hard = sum(f.enforcement == "hard" for f in findings)
    typer.echo(f"{len(findings)} finding(s), {hard} hard, in {len(files)} file(s)")
    if hard:
        raise typer.Exit(code=1)


def _sandbox(ctx: typer.Context, repo: Path) -> LocalSandbox:
    settings = _settings(ctx)
    config = settings.sandbox if settings else SandboxConfig()
    if (problem := container_problem(config)) is not None:
        raise _fail(problem)
    return make_sandbox(Root.at(repo), config, role="cli")


def _run_checks(
    ctx: typer.Context, repo: Path, resolved: Resolved, files: list[str]
) -> list[CheckFinding]:
    try:
        return asyncio.run(run_checks(_sandbox(ctx, repo), resolved, files))
    except (CheckError, ToolError) as exc:
        raise _fail(str(exc)) from exc


def _all_files(ctx: typer.Context, repo: Path) -> list[str]:
    try:
        done = asyncio.run(
            _sandbox(ctx, repo).execute(["rg", "--files", "--sort=path"], shown="rg", merge=False)
        )
    except ToolError as exc:
        raise _fail(str(exc)) from exc
    if done.exit_code == 1 and not done.stdout and not done.stderr.strip():
        return []  # rg --files exits 1, silently, when there are no files to list
    if done.exit_code != 0:
        raise _fail(f"rg --files failed: {done.stderr.strip() or done.render()}")
    if done.elided_bytes:
        raise _fail("rg --files output was elided; cannot enumerate all files, specify paths")
    return done.stdout.splitlines()


# ---------- version and state machine


# ---------- skills and the security policy (ADR-016)


SkillLayer = Annotated[
    str, typer.Option("--layer", help="repo (.msa/skills) or user (~/.config/msa/skills).")
]


def _layer(name: str) -> registry.LayerName:
    if name not in {"repo", "user"}:
        raise _fail(f"--layer {name!r}: expected repo or user")
    return "repo" if name == "repo" else "user"


def _registry(repo: Path) -> registry.Registry:
    try:
        return registry.Registry.load(repo.resolve())
    except registry.SkillError as exc:
        raise _fail(str(exc)) from exc


def _policy(repo: Path) -> policy.Policy:
    try:
        return policy.load(repo.resolve())
    except PreferenceError as exc:
        raise _fail(str(exc)) from exc


def _skill_settings(ctx: typer.Context) -> MsaConfig:
    settings = _settings(ctx)
    if settings is None:
        raise _fail("skills are checked against msa.toml's capabilities: it is missing")
    return settings


@skills_app.command(name="list")
def skills_list(repo: Repo = Path(".")) -> None:
    """Every skill, its versions, the roles of its latest version, and where it lives."""
    found = _registry(repo)
    if not found.ids():
        typer.echo("no skills")
        return
    for skill_id in found.ids():
        try:
            latest = found.latest(skill_id)
        except registry.SkillError as exc:
            typer.echo(f"{skill_id}: BROKEN: {exc}")
            continue
        roles = ", ".join(r.value for r in latest.roles)
        versions = ", ".join(found.versions(skill_id))
        typer.echo(f"{latest.reference}  [{roles}]  versions {versions}  {latest.source}")


@skills_app.command(name="show")
def skills_show(
    reference: Annotated[str, typer.Argument(metavar="ID[@VERSION]")], repo: Repo = Path(".")
) -> None:
    """A skill as its roles see it, inheritance resolved."""
    try:
        skill = _registry(repo).lookup(reference)
    except registry.SkillError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(registry.render([skill]), nl=False)
    tools = ", ".join(skill.allowed_tools) if skill.allowed_tools is not None else "any"
    typer.echo(f"\nroles: {', '.join(r.value for r in skill.roles)}\ntools: {tools}")
    typer.echo(f"lineage: {' -> '.join(skill.lineage)}\nsource: {skill.source}")


@skills_app.command(name="add")
def skills_add(
    ctx: typer.Context,
    file: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="The skill YAML.")],
    layer: SkillLayer = "repo",
    repo: Repo = Path("."),
) -> None:
    """Add a new skill version. Versions are immutable: to change one, add the next."""
    settings = _skill_settings(ctx)
    rules = _policy(repo)
    try:
        skill = registry.add(
            repo.resolve(),
            file.read_text(encoding="utf-8"),
            layer=_layer(layer),
            capabilities=settings.capabilities,
            forbidden=rules.forbidden_tools,
        )
    except registry.SkillError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"added {skill.reference} ({skill.source})")


@skills_app.command(name="export")
def skills_export(
    reference: Annotated[str, typer.Argument(metavar="ID[@VERSION]")], repo: Repo = Path(".")
) -> None:
    """A skill, inheritance resolved, as a standalone document another repository can add."""
    try:
        typer.echo(registry.export(_registry(repo).lookup(reference)), nl=False)
    except registry.SkillError as exc:
        raise _fail(str(exc)) from exc


@skills_app.command(name="delete")
def skills_delete(
    reference: Annotated[str, typer.Argument(metavar="ID@VERSION")],
    layer: SkillLayer = "repo",
    repo: Repo = Path("."),
) -> None:
    """Delete one version. Refused while another skill extends it."""
    try:
        path = registry.delete(repo.resolve(), reference, layer=_layer(layer))
    except registry.SkillError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"deleted {reference} ({path})")


@skills_app.command(name="check")
def skills_check(ctx: typer.Context, repo: Repo = Path(".")) -> None:
    """Resolve every skill and check what each grants against capabilities and policy."""
    settings = _skill_settings(ctx)
    found = _registry(repo)
    try:
        found.validate(settings.capabilities, _policy(repo).forbidden_tools)
    except registry.SkillError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"ok: {len(found.entries)} skill version(s)")


@policy_app.command(name="show")
def policy_show(repo: Repo = Path(".")) -> None:
    """The security policy in force: locked preferences and forbidden tools."""
    rules = _policy(repo)
    typer.echo(f"source: {rules.source}")
    if not rules.locked and not rules.forbidden_tools:
        typer.echo("no locks and no forbidden tools")
    for lock in rules.locked:
        why = f": {lock.reason}" if lock.reason else ""
        typer.echo(f"locked {lock.id} = {lock.enforcement}{why}")
    for role, tools in sorted(rules.forbidden_tools.items()):
        typer.echo(f"forbidden for {role.value}: {', '.join(tools)}")


# ---------- the HTTP API (ADR-015)


def _state_dir(ctx: typer.Context, db: Path | None) -> Path:
    return (db or _journal_settings(ctx).path).resolve().parent


@tokens_app.command(name="add")
def tokens_add(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="The person the token is for.")],
    role: Annotated[str, typer.Option(help="viewer, operator, approver or admin.")] = "viewer",
    db: Db = None,
) -> None:
    """Issue a token. It is printed once and stored only as a hash: keep it safe."""
    store = TokenStore(_state_dir(ctx, db) / "tokens.json")
    try:
        token = store.issue(name, TokenRole.named(role))
    except TokenError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(token)
    typer.echo(f"issued a {role} token for {name}; it is not shown again", err=True)


@tokens_app.command(name="list")
def tokens_list(ctx: typer.Context, db: Db = None) -> None:
    """Who holds a token, with which role. Tokens themselves are never stored."""
    found = list(TokenStore(_state_dir(ctx, db) / "tokens.json").principals())
    if not found:
        typer.echo("no tokens")
    for who, created in found:
        typer.echo(f"{who.name:<24}{who.role.name.lower():<10}{created}")


@tokens_app.command(name="revoke")
def tokens_revoke(ctx: typer.Context, name: str, db: Db = None) -> None:
    try:
        TokenStore(_state_dir(ctx, db) / "tokens.json").revoke(name)
    except TokenError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"revoked {name}'s token")


@app.command()
def serve(
    ctx: typer.Context,
    repo: Repo = Path("."),
    host: Annotated[str | None, typer.Option(help="[default: msa.toml]")] = None,
    port: Annotated[int | None, typer.Option(help="[default: msa.toml]")] = None,
    db: Db = None,
) -> None:
    """Serve the HTTP API for the runs in the state directory, and the repository."""
    settings = _settings(ctx)
    service = settings.service if settings else ServiceConfig()
    if settings is not None:
        tracing.configure(settings.observability.traces)
    app = create_app(
        ServiceSettings(
            repo=repo.resolve(),
            state_dir=_state_dir(ctx, db),
            config=settings,
            cors_origins=service.cors_origins,
            journal_url=_journal_url(_journal_settings(ctx), db),
            journal_schema=_journal_settings(ctx).schema_name,
            temporal=_temporal(ctx),
        )
    )
    uvicorn.run(app, host=host or service.host, port=port or service.port, log_level="info")


@app.command()
def version() -> None:
    """Print the version."""
    typer.echo(__version__)


@fsm_app.command()
def diagram(
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="Write to this file instead of stdout.")
    ] = None,
) -> None:
    """Render the state machine as Markdown with a Mermaid diagram."""
    text = render_markdown(TABLE)
    if output is None:
        typer.echo(text, nl=False)
        return
    output.write_text(text, encoding="utf-8")
    typer.echo(f"wrote {output}")


@fsm_app.command()
def check() -> None:
    """Statically verify the transition table: reachability, liveness, terminal shape."""
    problems = analyze(TABLE)
    for problem in problems:
        typer.echo(f"error: {problem}", err=True)
    if problems:
        raise typer.Exit(code=1)
    typer.echo(f"ok: {len(Phase)} phases, {len(TABLE)} rules, every live phase can reach COMPLETED")


# ---------- runs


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
        help="One role's effort for this run, e.g. coder=high (repeatable) [default: msa.toml].",
    ),
]


def _with_efforts(settings: MsaConfig | None, effort: list[str] | None, command: str) -> MsaConfig:
    """msa.toml with any --effort applied. The run journals each role's effort
    (``LiveEnvironment.efforts``), so a resume keeps it (README: "Comparing effort levels")."""
    if settings is None:
        raise _fail(f"{command} needs msa.toml: model ids and prices live there")
    try:
        return settings.with_efforts(parse_efforts(effort or ()))
    except ConfigError as exc:
        raise _fail(str(exc)) from exc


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
        float | None, typer.Option(min=0.000001, help="[default: msa.toml]")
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
        task = task_file.read_text(encoding="utf-8")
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
    url, schema = _journal_url(settings.journal, db), settings.journal.schema_name
    with open_journal(journal_path, url, schema=schema) as journal:
        try:
            state = _drive(
                rid,
                _drive_live(settings, journal, environment, rid, quiet=quiet, limits=limits),
            )
        except (JournalError, ValidationError, CassetteMiss) as exc:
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
    plan_gate: Annotated[PlanGate | None, typer.Option(help="[default: msa.toml]")] = None,
    escalation: Annotated[Escalation | None, typer.Option(help="[default: msa.toml]")] = None,
    budget_usd: Annotated[
        float | None, typer.Option(min=0.000001, help="[default: msa.toml]")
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
        raise _fail("resuming a live run needs msa.toml: model ids and prices live there")
    try:
        live_environment = LiveEnvironment.model_validate(environment)
    except ValidationError as exc:
        raise _fail(f"run {rid} has an unreadable environment: {exc}") from exc
    if live_environment.cassette_mode == "record":
        raise _fail(
            "a run that was recording a cassette cannot be resumed: the cassette would hold "
            "only the resumed half. Record it again from the start."
        )
    return _drive(
        rid, _drive_live(settings, journal, live_environment, rid, quiet=quiet, limits=None)
    )


@app.command()
def cancel(
    ctx: typer.Context,
    run_id: Run,
    reason: Annotated[str, typer.Option()] = "cancelled by operator",
    db: Db = None,
) -> None:
    """Journal a cancellation. A process still driving the run stops at its next commit."""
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
    """Pause a run: work in flight is cancelled and its budget released, and the clock
    stops. `msa resume` continues it. A process still driving it stops at its next
    commit. A run already waiting on a person cannot be paused: answer it or cancel it."""
    rid = RunId(run_id)
    with _journal(ctx, db) as journal:
        try:
            state = journal.load(rid)
            event = PauseRequested(at=SystemClock().stamp(state), by=_person(by), reason=reason)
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
    typer.Option("--by", help="Who is answering, for the audit trail. [default: your login]"),
]


def _person(by: str | None) -> str:
    """The person answering. Agents cannot answer: the core refuses any `agent:` name."""
    name = (by if by is not None else getpass.getuser()).strip()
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
            "pull request) [default: [publish].mode, else local]."
        ),
    ] = None,
    by: By = None,
    db: Db = None,
    quiet: Quiet = False,
    resume: Resume = True,
) -> None:
    """Answer a plan gate or a release: approve it, send it back, or stop the run. An
    approved release is committed to a local branch, then pushed, or pushed with a pull
    request opened, as --publish or [publish].mode says (ADR-018)."""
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


# ---------- msa eval (PLAN §11)

CorpusDir = Annotated[
    Path,
    typer.Option("--corpus", help="The corpus: repos/, tasks/ and decision.toml.", file_okay=False),
]
TaskIds = Annotated[
    list[str] | None, typer.Option("--task", help="Only this task (repeatable) [default: all].")
]


def _eval_sandbox(sandbox: SandboxConfig) -> SandboxConfig:
    """The corpus repositories have no environment of their own: their tools (pytest, ruff,
    mypy) run with this interpreter, as the live runs do on their fixture."""
    return sandbox.model_copy(update={"launcher": (sys.executable, "-m")})


def _eval_tasks(corpus: Path, task: list[str] | None) -> list[eval_corpus.Task]:
    try:
        return eval_corpus.load(corpus, frozenset(task or ()))
    except eval_corpus.CorpusError as exc:
        raise _fail(str(exc)) from exc


@eval_app.command(name="check")
def eval_check(
    ctx: typer.Context,
    corpus: CorpusDir = Path("evals"),
    task: TaskIds = None,
    parallel: Annotated[int, typer.Option(min=1, help="Tasks checked at once.")] = 4,
) -> None:
    """Check that every task is fit to score, spending nothing: on the base repository and
    with the reference, the gates and the visible tests pass; the hidden tests fail on the
    base and all pass with the reference."""
    settings = _settings(ctx)
    sandbox = _eval_sandbox(settings.sandbox if settings else SandboxConfig())
    tasks = _eval_tasks(corpus, task)
    with tempfile.TemporaryDirectory(prefix="msa-eval-check-") as tmp:
        found = asyncio.run(eval_validity.check_all(tasks, Path(tmp), sandbox, parallel=parallel))
    for task_id, problems in found.items():
        typer.echo(f"{'ok ' if not problems else 'BAD'} {task_id}")
        for problem in problems:
            typer.echo(f"    {problem}")
    unfit = [t for t, problems in found.items() if problems]
    typer.echo(f"{len(found) - len(unfit)} of {len(found)} task(s) fit to score")
    if unfit:
        raise typer.Exit(code=1)


@eval_app.command(name="run")
def eval_run(
    ctx: typer.Context,
    max_total_usd: Annotated[
        float,
        typer.Option(
            min=0.01, help="Start no run once this much is spent in total (required: it spends)."
        ),
    ],
    corpus: CorpusDir = Path("evals"),
    task: TaskIds = None,
    arm: Annotated[
        list[str] | None, typer.Option("--arm", help="An arm to run (repeatable) [default: B, D].")
    ] = None,
    out: Annotated[
        Path, typer.Option(help="Results directory; a rerun resumes it.", file_okay=False)
    ] = Path(".msa/evals"),
    budget_usd: Annotated[
        float | None, typer.Option(min=0.000001, help="Per run [default: msa.toml].")
    ] = None,
    repeats: Annotated[int, typer.Option(min=1, help="Runs per (task, arm).")] = 1,
    effort: EffortOption = None,
) -> None:
    """Run the corpus through the system with the real model, one live run per (task, arm),
    and score each delivered tree with the task's hidden tests. It spends: every run is
    capped by --budget-usd, and no run starts once --max-total-usd is spent."""
    settings = _with_efforts(_settings(ctx), effort, "msa eval run")
    settings = settings.model_copy(update={"sandbox": _eval_sandbox(settings.sandbox)})
    tasks = _eval_tasks(corpus, task)
    arms = arm or ["B", "D"]
    per_run = budget_usd or settings.limits.budget_usd
    try:
        for name in arms:
            eval_runner.arm_config(settings, name, per_run)
    except eval_runner.ArmUnavailable as exc:
        raise _fail(str(exc)) from exc
    planned = len(tasks) * len(arms) * repeats
    typer.echo(
        f"{planned} run(s), each capped at ${per_run:.2f} (one that errors is tried once "
        f"more); no run starts once ${max_total_usd:.2f} is spent. "
        f"Results: {out / eval_runner.RESULTS}"
    )

    def shown(r: eval_runner.Result) -> None:
        mark = "error" if r.error else "-" if r.resolved is None else "✓" if r.resolved else "✗"
        typer.echo(f"{mark:>5}  {r.task}  arm {r.arm}  ${r.spend_usd:.2f}  {r.phase}")

    asyncio.run(
        eval_runner.run_all(
            tasks,
            arms,
            settings,
            out,
            _client,
            budget_usd=per_run,
            max_total_usd=max_total_usd,
            repeats=repeats,
            on_result=shown,
        )
    )
    typer.echo(f"report: msa eval report {out}")


@eval_app.command(name="report")
def eval_report_command(
    results: Annotated[
        Path, typer.Argument(help="The results directory of msa eval run.", file_okay=False)
    ],
    corpus: CorpusDir = Path("evals"),
    output: Annotated[
        Path | None, typer.Option(help="Write the report here instead of printing it.")
    ] = None,
) -> None:
    """What each arm achieved, and what the registered decision rule (decision.toml) says."""
    found = eval_runner.read_results(results / eval_runner.RESULTS)
    if not found:
        raise _fail(f"no results in {results / eval_runner.RESULTS}")
    rule_file = corpus / "decision.toml"
    commit = subprocess.run(
        ["git", "log", "-1", "--format=%h %cs", "--", str(rule_file)],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    text = eval_report.render(found, eval_report.load_rules(rule_file), commit or None)
    if output is None:
        typer.echo(text, nl=False)
    else:
        output.write_text(text, encoding="utf-8")
        typer.echo(f"report: {output}")


def main() -> None:
    app()
