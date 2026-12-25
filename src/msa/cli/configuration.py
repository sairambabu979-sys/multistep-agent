"""``msa config``: write a starter msa.toml, validate it, and export its schema."""

from __future__ import annotations

import io
import re
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Annotated

import typer

from msa.cli.common import _fail
from msa.config import DEFAULT_CONFIG, ConfigError, Role, VerifyCommand, json_schema, load_config
from msa.runtime.verify import check_argv

PROBE_SECONDS = 300
# STATIC_ANALYSIS's commands, in [verify].commands order, and the module each one runs.
GATES: tuple[tuple[VerifyCommand, str], ...] = (
    ("ruff_check", "ruff"),
    ("ruff_format_check", "ruff"),
    ("mypy", "mypy"),
)

config_app = typer.Typer(
    no_args_is_help=True, help="Write a starter msa.toml, validate it, and export its schema."
)


def starter() -> str:
    """The starter settings shipped in the package: the repository's own msa.toml without
    its editor schema line (``make docs`` regenerates it; a test keeps the two equal)."""
    return files("msa").joinpath("starter.toml").read_text(encoding="utf-8")


@dataclass(frozen=True, slots=True)
class Fitted:
    """The starter, fitted to one repository: what changed and what the user should know."""

    text: str
    notes: tuple[str, ...]


def _run(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=PROBE_SECONDS,
        check=False,
    )


def _committed_tree(repo: Path, into: Path) -> bool:
    """HEAD's files, as a run's base tree holds them, unpacked into ``into``. The checkout
    itself is never touched: no check writes a cache into it."""
    archived = subprocess.run(
        ["git", "-C", str(repo), "archive", "--format=tar", "HEAD"],
        capture_output=True,
        timeout=PROBE_SECONDS,
        check=False,
    )
    if archived.returncode != 0:
        return False
    with tarfile.open(fileobj=io.BytesIO(archived.stdout)) as tar:
        tar.extractall(into, filter="data")
    return True


def _set(text: str, key: str, value: str) -> str:
    """Replace the first ``key = ...`` line: [sandbox]'s launcher, [verify]'s commands."""
    return re.sub(rf"^{key} = .*$", f"{key} = {value}", text, count=1, flags=re.MULTILINE)


def fit(text: str, repo: Path) -> Fitted:
    """Point the sandbox at ``repo``'s own environment, and enable only the static checks
    its committed tree passes today. A check the base tree already fails would fail every
    run, whatever the agents do."""
    repo = repo.resolve()
    notes: list[str] = []
    python = repo / ".venv" / "bin" / "python"
    if not python.exists():
        notes.append(
            f"no .venv in {repo}: the sandbox keeps the uv launcher, which needs a uv.lock "
            "and a synced environment (uv sync); otherwise set [sandbox].launcher to the "
            "Python that has the repository's dependencies, then run this again"
        )
        return Fitted(text, tuple(notes))
    text = _set(text, "launcher", f'["{python}", "-m"]')
    notes.append(f"launcher: {python} -m")
    found = {
        module: _run([str(python), "-m", module, "--version"], repo).returncode == 0
        for module in ("pytest", "ruff", "mypy")
    }
    if not found["pytest"]:
        notes.append("pytest is not installed there: the test gates need it (pip install pytest)")
    if not found["ruff"]:
        notes.append(
            "ruff is not installed there: the built-in coding preferences check every changed "
            "Python file with it, whatever [verify].commands says, so a run stops at static "
            "analysis without it (pip install ruff)"
        )
    enabled: list[VerifyCommand] = []
    with tempfile.TemporaryDirectory() as scratch:
        base = Path(scratch)
        if not _committed_tree(repo, base):
            notes.append("git archive HEAD failed: is this a git repository with a commit?")
        else:
            for command, module in GATES:
                if not found[module]:
                    notes.append(f"{command}: off ({module} is not installed there)")
                    continue
                # The runtime's own command line: `mypy` without a target fails, whatever
                # the tree, and a [tool.mypy] files list would check less than a run does.
                checked = _run([str(python), "-m", *check_argv(command, ())], base)
                if checked.returncode == 0:
                    enabled.append(command)
                    notes.append(f"{command}: on (the committed tree passes it)")
                else:
                    notes.append(
                        f"{command}: off (the committed tree fails it today; fix that, then "
                        "add it to [verify].commands)"
                    )
    text = _set(text, "commands", "[" + ", ".join(f'"{c}"' for c in enabled) + "]")
    return Fitted(text, tuple(notes))


@config_app.command(name="init")
def config_init(
    ctx: typer.Context,
    repo: Annotated[
        Path | None,
        typer.Option(
            "--repo",
            help="Fit the settings to this repository: its .venv, and the checks it passes.",
            file_okay=False,
            exists=True,
        ),
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="Replace an existing file.")] = False,
) -> None:
    """Write the starter settings (models, prices, limits, sandbox) to msa.toml, or to
    --config. With --repo, point the sandbox at that repository's .venv and enable only the
    static checks its committed tree passes today. Nothing is overwritten without --force."""
    path: Path = ctx.obj or DEFAULT_CONFIG
    if path.exists() and not force:
        raise _fail(f"{path} already exists; pass --force to replace it")
    text: str = starter()
    notes: tuple[str, ...] = ()
    if repo is not None:
        fitted = fit(text, repo)
        text, notes = fitted.text, fitted.notes
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    typer.echo(f"wrote {path}")
    for note in notes:
        typer.echo(f"  {note}")
    typer.echo("  check it:  msa config check")
    typer.echo('  run it:    msa run --repo <path> --task "..."  (needs ANTHROPIC_API_KEY)')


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
