from __future__ import annotations

import asyncio
import pickle
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from msa.config import postgres_url_problem
from msa.core import RunState
from msa.core.effects import AdmitRun
from msa.core.events import CancelRequested, RunAdmitted
from msa.core.ids import EffectId, RunId
from msa.core.values import Publication, PublishMode
from msa.runtime.clock import LogicalClock
from msa.runtime.codec import STATE_VERSION, CodecError
from msa.runtime.interpreter import Interpreter
from msa.runtime.journal import (
    ROLLUP_COLUMNS,
    SCHEMA_VERSION,
    DuplicateRun,
    JournalConflict,
    JournalCorrupt,
    JournalError,
    PastTheEnd,
    PostgresJournal,
    RunRollup,
    SqliteJournal,
    SqlJournal,
    UnknownRun,
    open_journal,
)
from msa.runtime.simulation import Profile, SimulatedEnvironment, SimulationConfig, digest
from tests.support.driver import Driver
from tests.support.factory import limits, run_started
from tests.support.journals import BACKENDS, POSTGRES_URL, Opener, opener_for

RUN = RunId("run-1")


def simulate(journal: SqlJournal, *, seed: int = 0, snapshot_every: int = 4) -> RunState:
    config = SimulationConfig(seed=seed, profile=Profile.HAPPY)
    interpreter = Interpreter(
        journal, SimulatedEnvironment(config), clock=LogicalClock(), snapshot_every=snapshot_every
    )
    return asyncio.run(
        interpreter.start(
            run_id=RUN,
            task_digest=digest("t"),
            limits=limits(),
            environment=config.model_dump(mode="json"),
        )
    )


@pytest.fixture(params=BACKENDS)
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Opener]:
    yield from opener_for(request.param, tmp_path / "nested")


@pytest.fixture
def journal(store: Opener) -> Iterator[SqlJournal]:
    with store() as opened:
        yield opened


@pytest.fixture
def sqlite_journal(tmp_path: Path) -> Iterator[SqliteJournal]:
    with SqliteJournal(tmp_path / "nested" / "runs.db") as opened:
        yield opened


def expected_rollup(state: RunState) -> tuple[object, ...]:
    return (
        state.phase.value,
        state.outcome.reason.value if state.outcome else None,
        state.ledger.spent.usd_micros,
        state.paused.total_seconds(),
        state.waiting_since is not None,
        state.revisions,
        (state.updated_at - state.started_at - state.paused).total_seconds(),
    )


def rollup_of(row: RunRollup) -> tuple[object, ...]:
    return (
        row.phase,
        row.outcome_reason,
        row.spent_usd_micros,
        row.paused_seconds,
        row.waiting,
        row.revisions,
        row.working_seconds,
    )


def test_the_runs_table_keeps_each_runs_rollups_at_its_head(journal: SqlJournal) -> None:
    """Written with every append, in its transaction: what /api/metrics reads (ADR-023)."""
    final = simulate(journal)
    (row,) = journal.rollups()
    assert row.run_id == RUN
    assert rollup_of(row) == expected_rollup(journal.load(RUN)) == expected_rollup(final)
    assert final.ledger.spent.usd_micros > 0  # a run that spent, so the column means something


def test_a_v1_journal_gains_its_rollups_from_each_runs_state_when_opened(store: Opener) -> None:
    """A journal from before the rollups: the columns are added and filled once, on open."""
    with store() as opened:
        final = simulate(opened)
        for name in ROLLUP_COLUMNS:
            opened._run(f"ALTER TABLE runs DROP COLUMN {name}")
        if isinstance(opened, SqliteJournal):
            opened._run("PRAGMA user_version = 1")
        else:
            opened._run("UPDATE msa_schema SET version = 1")
    with store() as reopened:
        (row,) = reopened.rollups()
        assert rollup_of(row) == expected_rollup(final)
        assert reopened.load(RUN) == final  # nothing else changed
        if isinstance(reopened, SqliteJournal):
            assert reopened._run("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_publication_retries_are_numbered_and_kept_in_order(journal: SqlJournal) -> None:
    simulate(journal)
    failed = Publication(mode=PublishMode.PUSH, branch="aegis/run-1", commit="c" * 40, error="x")
    pushed = failed.model_copy(update={"error": None, "remote": "origin"})
    assert journal.record_publication(RUN, by="ada", publication=failed) == 1
    assert journal.record_publication(RUN, by="bo", publication=pushed) == 2
    attempts = journal.publications(RUN)
    assert [(a.attempt, a.principal, a.publication) for a in attempts] == [
        (1, "ada", failed),
        (2, "bo", pushed),
    ]
    with pytest.raises(UnknownRun):
        journal.record_publication(RunId("nope"), by="ada", publication=failed)


def test_a_v2_journal_gains_its_publication_table_when_opened(store: Opener) -> None:
    with store() as opened:
        final = simulate(opened)
        opened._run("DROP TABLE publications")
        if isinstance(opened, SqliteJournal):
            opened._run("PRAGMA user_version = 2")
        else:
            opened._run("UPDATE msa_schema SET version = 2")
    with store() as reopened:
        assert reopened.publications(RUN) == []
        assert reopened.load(RUN) == final


def test_a_journaled_run_loads_back_to_its_exact_state(journal: SqlJournal) -> None:
    final = simulate(journal)
    assert journal.load(RUN) == final
    assert journal.verify(RUN).ok


def test_the_sqlite_journal_is_durable_wal(sqlite_journal: SqlJournal) -> None:
    assert sqlite_journal._run("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert sqlite_journal._run("PRAGMA synchronous").fetchone()[0] == 2  # FULL


def test_the_postgres_journal_commits_synchronously(tmp_path: Path) -> None:
    for postgres in opener_for("postgres", tmp_path):
        with postgres() as journal:
            assert journal._run("SHOW synchronous_commit").fetchone()[0] == "on"


def test_time_travel_loads_any_past_state(journal: SqlJournal) -> None:
    final = simulate(journal, snapshot_every=3)
    events = journal.events(RUN)
    for seq in range(1, final.seq + 1):
        assert journal.load(RUN, upto=seq).seq == seq
    assert journal.load(RUN, upto=final.seq) == final
    assert len(events) == final.seq
    with pytest.raises(PastTheEnd, match=f"seq {final.seq + 1} is past the end") as past:
        journal.load(RUN, upto=final.seq + 1)
    assert (past.value.seq, past.value.head) == (final.seq + 1, final.seq)
    copy = pickle.loads(pickle.dumps(past.value))  # it can cross a process boundary
    assert (type(copy), str(copy)) == (PastTheEnd, str(past.value))
    # events() still clamps: Temporal's commit recovery reads one seq that may not exist yet.
    assert journal.events(RUN, upto=10_000) == events
    with pytest.raises(JournalError, match="start at 1"):
        journal.load(RUN, upto=0)


def test_snapshots_are_written_periodically_and_at_the_end(journal: SqlJournal) -> None:
    final = simulate(journal, snapshot_every=4)
    expected = sorted({*range(4, final.seq + 1, 4), final.seq})
    assert [seq for seq, _ in journal.snapshots(RUN)] == expected


def test_a_run_id_can_only_be_created_once(journal: SqlJournal) -> None:
    simulate(journal)
    with pytest.raises(DuplicateRun):
        simulate(journal)


def test_a_second_writer_gets_a_conflict_not_an_interleaving(journal: SqlJournal) -> None:
    d = Driver()
    journal.create({"kind": "test"}, run_started(), d.state)
    step = d.complete(AdmitRun, RunAdmitted)
    journal.append(d.events[-1], step.state, snapshot=False)
    # A second writer that loaded seq 1 and computed its own seq 2 loses the race.
    rival = Driver()
    rival_step = rival.send(CancelRequested(at=rival.tick(), reason="rival"))
    with pytest.raises(JournalConflict, match="expected head 1, found 2"):
        journal.append(rival.events[-1], rival_step.state, snapshot=False)


def test_unknown_runs_are_reported(journal: SqlJournal) -> None:
    for read in (journal.load, journal.events, journal.environment):
        with pytest.raises(UnknownRun):
            read(RunId("nope"))


def _drop_snapshots(journal: SqlJournal) -> None:
    """``load`` trusts snapshots (they are a cache). Corruption *behind* a snapshot is found
    by ``verify``; dropping them makes ``load`` read the damaged history itself."""
    journal._run("DELETE FROM snapshots")


def test_load_trusts_snapshots_and_verify_audits_behind_them(journal: SqlJournal) -> None:
    final = simulate(journal)
    journal._run("UPDATE events SET payload = '{}' WHERE run_id = ? AND seq = 2", (RUN,))
    assert journal.load(RUN) == final  # served from the terminal snapshot
    with pytest.raises(JournalCorrupt):
        journal.verify(RUN)  # reads every event, so the damage surfaces


def test_a_gap_in_the_history_is_corruption_not_truncation(journal: SqlJournal) -> None:
    simulate(journal)
    _drop_snapshots(journal)
    journal._run("DELETE FROM events WHERE run_id = ? AND seq = 3", (RUN,))
    with pytest.raises(JournalCorrupt, match="not contiguous"):
        journal.load(RUN)


def test_an_undecodable_payload_is_corruption(journal: SqlJournal) -> None:
    simulate(journal)
    _drop_snapshots(journal)
    journal._run("UPDATE events SET payload = '{}' WHERE run_id = ? AND seq = 2", (RUN,))
    with pytest.raises(JournalCorrupt):
        journal.load(RUN)


def test_an_event_from_a_newer_msa_is_corruption(journal: SqlJournal) -> None:
    simulate(journal)
    _drop_snapshots(journal)
    journal._run("UPDATE events SET v = 99 WHERE run_id = ? AND seq = 2", (RUN,))
    with pytest.raises(JournalCorrupt, match="newer msa"):
        journal.load(RUN)


def test_a_journal_that_cannot_be_replayed_is_corruption(journal: SqlJournal) -> None:
    simulate(journal)
    stale = RunAdmitted(at=LogicalClock().epoch, effect_id=EffectId("run-1:1:0"))
    journal._run(
        "UPDATE events SET kind = ?, payload = ? WHERE run_id = ? AND seq = 3",
        (stale.kind, stale.model_dump_json(), RUN),
    )
    verification = journal.verify(RUN)
    assert not verification.ok
    assert "rejected on replay" in verification.divergences[0]
    _drop_snapshots(journal)
    with pytest.raises(JournalCorrupt, match="rejected on replay"):
        journal.load(RUN)


def test_verify_detects_a_snapshot_that_disagrees_with_history(journal: SqlJournal) -> None:
    final = simulate(journal, snapshot_every=2)
    (seq, snap), *_ = journal.snapshots(RUN)
    tampered = snap.model_copy(update={"replans": 1})
    journal._run(
        "UPDATE snapshots SET state = ? WHERE run_id = ? AND seq = ?",
        (tampered.model_dump_json(), RUN, seq),
    )
    result = journal.verify(RUN)
    assert result.divergences == (f"snapshot at seq {seq} differs from replay",)
    assert result.events == final.seq


def test_snapshots_of_another_state_version_are_ignored(journal: SqlJournal) -> None:
    final = simulate(journal, snapshot_every=2)
    journal._run("UPDATE snapshots SET v = ?", (STATE_VERSION - 1,))
    assert list(journal.snapshots(RUN)) == []
    assert journal.load(RUN) == final  # rebuilt from events alone


def test_an_unsupported_sqlite_schema_version_refuses_to_open(tmp_path: Path) -> None:
    db = tmp_path / "runs.db"
    SqliteJournal(db).close()
    raw = sqlite3.connect(db)
    raw.execute("PRAGMA user_version = 99")
    raw.close()
    with pytest.raises(JournalCorrupt, match="schema v99"):
        SqliteJournal(db)


def test_an_unsupported_postgres_schema_version_refuses_to_open(tmp_path: Path) -> None:
    for postgres in opener_for("postgres", tmp_path):
        with postgres() as journal:
            journal._run("UPDATE msa_schema SET version = 99")
        with pytest.raises(JournalCorrupt, match="schema v99"):
            postgres()


def test_reopening_an_existing_journal_keeps_its_runs(store: Opener) -> None:
    with store() as first:
        final = simulate(first)
    with store() as again:
        assert again.load(RUN) == final


def test_two_connections_race_and_exactly_one_append_wins(store: Opener) -> None:
    """Two writers on separate connections, as two processes would be: the second
    compare-and-set fails whichever backend holds the journal."""
    d = Driver()
    with store() as first, store() as second:
        first.create({"kind": "test"}, run_started(), d.state)
        step = d.complete(AdmitRun, RunAdmitted)
        first.append(d.events[-1], step.state, snapshot=False)
        rival = Driver()
        rival_step = rival.send(CancelRequested(at=rival.tick(), reason="rival"))
        with pytest.raises(JournalConflict, match="expected head 1, found 2"):
            second.append(rival.events[-1], rival_step.state, snapshot=False)
        assert second.load(RUN) == step.state


def test_a_journal_url_with_a_password_is_refused() -> None:
    with pytest.raises(JournalError, match="holds a password"):
        PostgresJournal("postgresql://msa:hunter2@localhost/msa")
    with pytest.raises(JournalError, match="starts with postgresql://"):
        PostgresJournal("mysql://localhost/msa")
    assert postgres_url_problem("postgresql://msa@localhost:5432/msa") is None
    assert postgres_url_problem("postgres://localhost/msa") is None


def test_open_journal_picks_the_backend(tmp_path: Path) -> None:
    with open_journal(tmp_path / "runs.db") as journal:
        assert isinstance(journal, SqliteJournal)
    for _ in opener_for("postgres", tmp_path):
        with open_journal(tmp_path / "unused.db", POSTGRES_URL) as journal:
            assert isinstance(journal, PostgresJournal)
        assert not (tmp_path / "unused.db").exists()


def test_runs_are_listed_with_their_outcome_and_environment(journal: SqlJournal) -> None:
    final = simulate(journal)
    (summary,) = journal.runs()
    assert summary.run_id == RUN
    assert summary.head_seq == final.seq
    assert summary.phase == "completed"
    assert summary.outcome is not None
    assert summary.outcome["reason"] == "completed"
    assert summary.environment["kind"] == "simulation"


def test_an_in_memory_sqlite_journal_works() -> None:
    with SqliteJournal(":memory:") as journal:
        final = simulate(journal)
        assert journal.load(RUN) == final


def test_only_journaled_event_types_can_be_appended(journal: SqlJournal) -> None:
    class Rogue(CancelRequested):
        pass

    d = Driver()
    journal.create({"kind": "test"}, run_started(), d.state)
    step = d.send(CancelRequested(at=d.tick(), reason="x"))
    with pytest.raises(CodecError, match="not a journaled event type"):
        journal.append(Rogue(at=d.clock, reason="x"), step.state, snapshot=False)


def test_cancel_events_round_trip_through_the_journal(journal: SqlJournal) -> None:
    d = Driver()
    journal.create({"kind": "test"}, run_started(), d.state)
    event = CancelRequested(at=d.tick(), reason="stop")
    step = d.send(event)
    journal.append(event, step.state, snapshot=True)
    assert journal.load(RunId("run-1")) == step.state


def test_a_snapshot_filed_under_the_wrong_seq_is_corruption(journal: SqlJournal) -> None:
    final = simulate(journal, snapshot_every=1_000)
    journal._run("UPDATE snapshots SET seq = seq - 1 WHERE run_id = ?", (RUN,))
    with pytest.raises(JournalCorrupt, match=f"holds the state for seq {final.seq}"):
        journal.load(RUN)
