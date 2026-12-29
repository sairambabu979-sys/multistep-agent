"""Runs that stop part-way and carry on (ADR-025): paused by an operator, or by an API that
could not be used, and runs that a second process tries to drive.

Whole live runs, as in ``test_m6_runs``: only the model is scripted. One script serves both
halves of a run, so a step that bought a turn again would run out of answers, and the turns'
tokens are known, so a ledger that lost some of them shows.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from msa.core.values import Phase
from msa.llm import fake
from msa.llm.client import LlmError, Request, Response
from msa.llm.store import MemoryResponseStore
from msa.runtime import control
from msa.runtime.clock import LogicalClock
from msa.runtime.journal import AlreadyDriven, SqliteJournal
from tests.support.runs import (
    APPROVER,
    GOOD_GREETER,
    RUN,
    Harness,
    RoleScripts,
    Started,
    author_script,
    coder_script,
    make_harness,
    planner_script,
)

TURNS = [*planner_script(), *coder_script(GOOD_GREETER), *author_script()]
TOKENS = fake.usage()["output_tokens"] * len(TURNS)  # what the run's answers hold


@pytest.fixture
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Harness:
    monkeypatch.setenv("MSA_USER_PREFERENCES", str(tmp_path / "no-user-layer.yaml"))
    monkeypatch.setattr("msa.runtime.interpreter.WATCH_SECONDS", 0.05)
    monkeypatch.setattr("msa.runtime.artifacts.HANDOVER_SECONDS", 0.2)
    harness = make_harness(tmp_path)
    kept = MemoryResponseStore()
    harness.store = lambda: kept  # one for both halves, as the file msa run keeps
    harness.observer = Started(tmp_path / "started.log")
    return harness


def carries_on(harness: Harness, client: RoleScripts, journal: SqliteJournal) -> None:
    """Resume the paused run: it completes, having bought and counted every turn once."""
    with journal:
        control.resume(journal, RUN, LogicalClock(), by=APPROVER)
    final, journal = harness.resume(client)
    journal.close()
    assert final.phase is Phase.COMPLETED, final.outcome
    assert client.exhausted
    assert final.ledger.spent.output_tokens == TOKENS
    assert not final.ledger.reservations


def test_a_paused_step_carries_on_where_it_was(harness: Harness) -> None:
    class PausedWhileCoding(RoleScripts):
        coding = 0

        async def create(self, request: Request) -> Response:
            if self.role_of(request) == "coder":
                self.coding += 1
                if self.coding == 3:  # an operator, in another terminal
                    with SqliteJournal(harness.state_dir / "runs.db") as theirs:
                        control.pause(theirs, RUN, LogicalClock(), by="grace", reason="lunch")
                    await asyncio.Event().wait()  # until the driver stops the step
            return await super().create(request)

    client = PausedWhileCoding(
        planner=planner_script(), coder=coder_script(GOOD_GREETER), tester=author_script()
    )
    paused, journal = harness.run(client, approve_release=False)
    assert paused.phase is Phase.PAUSED
    assert "lunch" in (harness.run_dir / "question.md").read_text(encoding="utf-8")
    carries_on(harness, client, journal)


@pytest.mark.parametrize(
    "error",
    [
        LlmError("connection", "network is unreachable"),
        LlmError("bad_request", "Your credit balance is too low", status=400),
    ],
    ids=["outage", "no credit"],
)
def test_an_api_that_cannot_be_used_pauses_the_run(harness: Harness, error: LlmError) -> None:
    coder = coder_script(GOOD_GREETER)
    client = RoleScripts(
        planner=planner_script(), coder=[*coder[:2], error, *coder[2:]], tester=author_script()
    )
    paused, journal = harness.run(client, approve_release=False)
    assert paused.phase is Phase.PAUSED
    question = (harness.run_dir / "question.md").read_text(encoding="utf-8")
    assert f"the model API could not be used: turn 2 failed: {error}" in question
    assert f"msa resume {RUN}" in question
    carries_on(harness, client, journal)


def test_a_second_process_cannot_drive_the_run_too(harness: Harness) -> None:
    refused: list[str] = []

    class First(RoleScripts):
        async def create(self, request: Request) -> Response:
            if self.role_of(request) == "coder" and not refused:
                with (
                    SqliteJournal(harness.state_dir / "runs.db") as theirs,
                    pytest.raises(AlreadyDriven) as caught,
                ):
                    await harness.interpreter(RoleScripts(), theirs).resume(RUN)
                refused.append(str(caught.value))
            return await super().create(request)

    client = First(
        planner=planner_script(), coder=coder_script(GOOD_GREETER), tester=author_script()
    )
    final, journal = harness.run(client)
    journal.close()
    assert final.phase is Phase.COMPLETED, final.outcome
    assert refused == [f"run {RUN} is being driven by another process"]
    assert isinstance(harness.observer, Started)
    started = [kind for _, kind in harness.observer.lines()]
    assert started.count("implement_plan") == started.count("author_acceptance_tests") == 1
