"""Help text survives Rich markup.

Typer renders every help string as Rich markup, and Rich drops anything in square brackets that
looks like a tag: "Journal database [default: from msa.toml]." printed as "Journal database .",
and "[publish].mode" as ".mode". Help in this CLI is plain text, so a literal bracket is written
"\\[" and Rich prints it as "[".
"""

from __future__ import annotations

from collections.abc import Iterator

import typer
import typer.core
import typer.main
from rich.text import Text
from typer.testing import CliRunner

from msa import cli

runner = CliRunner()


def _contexts(ctx: typer.Context) -> Iterator[typer.Context]:
    yield ctx
    group = ctx.command
    if isinstance(group, typer.core.TyperGroup):
        for name in group.list_commands(ctx):
            command = group.get_command(ctx, name)
            assert command is not None
            yield from _contexts(typer.Context(command, info_name=name, parent=ctx))


def _help_texts() -> Iterator[tuple[str, str]]:
    root = typer.Context(typer.main.get_command(cli.app), info_name="msa")
    for ctx in _contexts(root):
        command = ctx.command
        texts = [command.help, command.short_help, command.epilog]
        texts += [getattr(param, "help", None) for param in command.params]
        yield from ((ctx.command_path, text) for text in texts if isinstance(text, str))


def _rendered(*args: str) -> str:
    result = runner.invoke(cli.app, [*args, "--help"], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    plain = Text.from_ansi(result.output).plain  # CI forces a terminal, which adds colour codes
    return " ".join(plain.replace("│", " ").split())


def test_no_help_text_is_lost_to_rich_markup() -> None:
    texts = list(_help_texts())
    lost = [
        (path, text)
        for path, text in texts
        if Text.from_markup(text).plain != text.replace("\\[", "[")
    ]
    assert len(texts) > 100  # the walk reached every command's options, not just the root
    assert lost == []


def test_bracketed_help_text_is_printed() -> None:
    worker = _rendered("worker")
    assert "journal ([temporal] in msa.toml)" in worker
    assert "Journal database [default: from msa.toml]." in worker

    approve = _rendered("approve")
    assert "as --publish or [publish].mode says" in approve
    assert "[default: [publish].mode, else local]" in approve
    assert "Who is answering, for the audit trail. [default: your login]" in approve
    assert "\\[" not in approve

    assert "--host <str> [default: msa.toml]" in _rendered("serve")
    assert "Only this task (repeatable) [default: all]." in _rendered("eval", "run")


def test_help_paragraphs_have_no_hard_line_breaks() -> None:
    """Rich keeps a single newline, then wraps again: a docstring wrapped at 90 columns
    printed as ragged half-lines on an 80-column terminal."""
    broken = [
        (path, text)
        for path, text in _help_texts()
        if any("\n" in p and not p.startswith("\b") for p in text.split("\n\n"))
    ]
    assert broken == []


def test_unwrap_preserves_literal_blocks_and_unwraps_group_help() -> None:
    plain_group = typer.Typer(help="First group line\nsecond group line.")

    @plain_group.command()
    def noop() -> None:
        """No-op."""

    cb_group = typer.Typer()

    @cb_group.callback()
    def _group() -> None:
        """Callback line\ncontinued."""

    @cb_group.command()
    def cb_cmd() -> None:
        """No-op."""

    sub = typer.Typer()

    @sub.command()
    def cmd() -> None:
        """Prose line one
        prose line two.

        \b
        literal one
        literal two
        """

    root = typer.Typer()
    root.add_typer(plain_group, name="plain")
    root.add_typer(cb_group, name="cb")
    root.add_typer(sub, name="sub", help="Short\nsummary.")
    cli._unwrap(root)

    def plain_output(*args: str) -> str:
        result = runner.invoke(root, [*args, "--help"], env={"COLUMNS": "120"})
        assert result.exit_code == 0, result.output
        return Text.from_ansi(result.output).plain

    root_help = plain_output()
    assert "First group line second group line." in root_help
    assert "Callback line continued." in root_help
    assert "Short summary." in root_help
    assert "First group line second group line." in plain_output("plain")
    assert "Callback line continued." in plain_output("cb")
    assert "Short summary." in plain_output("sub")

    cmd_help = plain_output("sub", "cmd")
    assert "Prose line one prose line two." in cmd_help
    assert any(line.strip() == "literal one" for line in cmd_help.splitlines())
    assert any(line.strip() == "literal two" for line in cmd_help.splitlines())
