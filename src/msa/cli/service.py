"""The HTTP API and the Temporal worker (ADR-015, ADR-017): ``msa serve``,
``msa worker``, ``msa version`` and ``msa tokens``."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer
import uvicorn

from msa import __version__
from msa.config import ServiceConfig
from msa.observability import tracing
from msa.service.app import Settings as ServiceSettings
from msa.service.app import create_app, default_factory
from msa.service.tokens import Role as TokenRole
from msa.service.tokens import TokenError, TokenStore

if TYPE_CHECKING:
    from temporalio.client import Client

from msa.cli.common import (
    Db,
    Repo,
    _fail,
    _journal_settings,
    _journal_url,
    _settings,
    _state_dir,
    app,
)
from msa.cli.temporal import _on_temporal, _temporal, _temporal_module, _temporal_needed

tokens_app = typer.Typer(no_args_is_help=True, help="Issue and revoke API tokens.")


@app.command()
def worker(ctx: typer.Context, repo: Repo = Path("."), db: Db = None) -> None:
    """Drive runs on Temporal: host their workflows and execute their effects, journaling
    every event to this state directory's journal (\\[temporal] in msa.toml)."""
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
    try:
        found = list(TokenStore(_state_dir(ctx, db) / "tokens.json").principals())
    except TokenError as exc:
        raise _fail(str(exc)) from exc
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
    host: Annotated[str | None, typer.Option(help="\\[default: msa.toml]")] = None,
    port: Annotated[int | None, typer.Option(help="\\[default: msa.toml]")] = None,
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
