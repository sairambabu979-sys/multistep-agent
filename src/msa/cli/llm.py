"""``msa llm``: check and record the model API connection."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer

from msa.cli import common
from msa.cli.common import NO_SETTINGS, _fail, _settings, _usd
from msa.config import MsaConfig
from msa.llm.cassette import CassetteClient, CassetteMiss
from msa.llm.client import MessagesClient
from msa.llm.gateway import InvocationError
from msa.llm.ping import TOKEN, PingReport, ping

llm_app = typer.Typer(no_args_is_help=True, help="Check and record the model API connection.")


async def _ping(settings: MsaConfig, record: Path | None, replay: Path | None) -> PingReport:
    if replay is not None:
        return await ping(CassetteClient(replay, mode="replay"), settings)
    live = common._live_client(settings)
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
        raise _fail(f"msa llm ping needs msa.toml: model ids and prices live there; {NO_SETTINGS}")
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
