"""``msa config``: validate msa.toml and export its schema."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from msa.cli.common import _fail
from msa.config import DEFAULT_CONFIG, ConfigError, Role, json_schema, load_config

config_app = typer.Typer(no_args_is_help=True, help="Validate msa.toml and export its schema.")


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
