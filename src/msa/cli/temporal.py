"""Driving runs on Temporal (ADR-017), for the commands that can."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Annotated, Any

import typer

from msa.config import TemporalConfig
from msa.core import RunState
from msa.core.events import EventBase
from msa.core.ids import Digest, RunId
from msa.core.values import Limits
from msa.runtime.journal import SqlJournal

if TYPE_CHECKING:
    from temporalio.client import Client

from msa.cli.common import _fail, _journal_settings, _settings

TemporalFlag = Annotated[
    bool,
    typer.Option(
        "--temporal", help="Drive the run on Temporal (\\[temporal] in msa.toml): `msa worker`."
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
            environment=environment,
            clock=clock,
            snapshot_every=snapshot_every,
            task_queue=config.task_queue,
        ),
    )
    typer.echo(f"{rid}: handed to Temporal ({temporal.workflow_id(rid)})")
