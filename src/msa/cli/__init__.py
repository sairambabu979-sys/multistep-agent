"""Command-line entry point: ``msa``.

One module per command group. Importing a module registers its commands on ``app``,
and ``msa --help`` lists them in that order: ``service``'s (worker, serve, version)
before ``runs``'.
"""

from __future__ import annotations

import inspect
import re

import typer

from msa.cli.service import tokens_app

# isort: split
from msa.cli import runs  # noqa: F401  (imported to register its commands)
from msa.cli.common import app
from msa.cli.configuration import config_app
from msa.cli.evals import eval_app
from msa.cli.fsm import fsm_app
from msa.cli.llm import llm_app
from msa.cli.prefs import prefs_app
from msa.cli.skills import policy_app, skills_app

__all__ = ["app", "main"]

app.add_typer(fsm_app, name="fsm")
app.add_typer(config_app, name="config")
app.add_typer(llm_app, name="llm")
app.add_typer(prefs_app, name="prefs")
app.add_typer(skills_app, name="skills")
app.add_typer(tokens_app, name="tokens")
app.add_typer(policy_app, name="policy")
app.add_typer(eval_app, name="eval")


def _unwrap(group: typer.Typer) -> None:
    """Typer's Rich help keeps a docstring's line breaks and then wraps again to the
    terminal, so join each paragraph's lines and let it wrap once."""
    for command in group.registered_commands:
        if doc := command.help or inspect.getdoc(command.callback):
            command.help = re.sub(r"(?<!\n)\n(?!\n)", " ", doc)
    for sub in group.registered_groups:
        if sub.typer_instance is not None:
            _unwrap(sub.typer_instance)


_unwrap(app)


def main() -> None:
    app()
