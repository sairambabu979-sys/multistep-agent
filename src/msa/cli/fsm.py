"""``msa fsm``: inspect the orchestrator state machine."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from msa.cli.common import _write_text
from msa.core.graph import analyze, render_markdown
from msa.core.transitions import TABLE
from msa.core.values import Phase

fsm_app = typer.Typer(no_args_is_help=True, help="Inspect the orchestrator state machine.")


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
    _write_text(output, text)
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
