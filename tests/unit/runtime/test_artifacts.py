"""A run's files: content-addressed artifacts that verify themselves, and records."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

from msa.core.ids import Digest
from msa.runtime.artifacts import ArtifactMissing, RunFiles, digest_of
from msa.runtime.journal import AlreadyDriven


def test_artifacts_are_addressed_by_their_content(tmp_path: Path) -> None:
    files = RunFiles.for_run(tmp_path, "run-1")
    digest = files.put("plan text")
    assert digest == digest_of(b"plan text")
    assert files.put(b"plan text") == digest  # idempotent
    assert files.text(digest) == "plan text"
    assert (tmp_path / "runs" / "run-1" / "artifacts" / digest.removeprefix("sha256:")).exists()


def test_a_missing_or_corrupt_artifact_is_refused(tmp_path: Path) -> None:
    files = RunFiles(tmp_path)
    with pytest.raises(ArtifactMissing, match="no artifact"):
        files.get(digest_of(b"never stored"))
    digest = files.put("original")
    (tmp_path / "artifacts" / digest.removeprefix("sha256:")).write_bytes(b"tampered")
    with pytest.raises(ArtifactMissing, match="corrupt"):
        files.get(digest)
    with pytest.raises(ArtifactMissing, match="not an artifact digest"):
        files.get(Digest("sha256:../../etc/passwd"))


def test_records_append_and_survive_a_torn_line(tmp_path: Path) -> None:
    files = RunFiles(tmp_path)
    assert files.records("log.jsonl") == []
    files.record("log.jsonl", {"n": 1})
    files.record("log.jsonl", {"n": 2})
    with (tmp_path / "log.jsonl").open("a", encoding="utf-8") as handle:
        handle.write('{"n": 3')  # a crash mid-write
    assert files.records("log.jsonl") == [{"n": 1}, {"n": 2}]
    files.record("log.jsonl", {"n": 4})  # after the crash: on a line of its own
    assert files.records("log.jsonl") == [{"n": 1}, {"n": 2}, {"n": 4}]


def test_named_files_round_trip(tmp_path: Path) -> None:
    files = RunFiles(tmp_path / "deep")
    assert files.read("report.md") is None
    path = files.write("report.md", "# Run\n")
    assert path.read_text(encoding="utf-8") == "# Run\n"
    assert files.read("report.md") == "# Run\n"


@pytest.mark.parametrize("char", ["\u2028", "\u2029", "\x85", "\x0c", "\r"])
def test_a_record_survives_every_character_its_text_may_hold(tmp_path: Path, char: str) -> None:
    """JSON leaves U+2028 and others as they are, and str.splitlines would cut there: a
    review finding quoting one was dropped, silently."""
    files = RunFiles(tmp_path)
    files.record("findings.jsonl", {"claim": f"a{char}b"})
    files.record("findings.jsonl", {"claim": "next"})
    assert files.records("findings.jsonl") == [{"claim": f"a{char}b"}, {"claim": "next"}]


def test_a_file_torn_inside_a_character_is_still_readable(tmp_path: Path) -> None:
    files = RunFiles(tmp_path)
    files.record("log.jsonl", {"n": 1})
    with (tmp_path / "log.jsonl").open("ab") as handle:
        handle.write('{"claim": "é'.encode()[:-1])
    assert files.records("log.jsonl") == [{"n": 1}]


# ---------- one driver per run (ADR-025)


def test_a_second_driver_is_refused_while_the_first_is_at_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("msa.runtime.artifacts.HANDOVER_SECONDS", 0.2)

    async def scenario() -> None:
        async with RunFiles.for_run(tmp_path, "run-1").driving():
            with pytest.raises(AlreadyDriven, match="run run-1 is being driven by another"):
                async with RunFiles.for_run(tmp_path, "run-1").driving():
                    raise AssertionError("two drivers")
            async with RunFiles.for_run(tmp_path, "run-2").driving():
                pass  # another run is another matter

    asyncio.run(scenario())


def test_a_driver_waits_for_the_one_before_it_to_stop(tmp_path: Path) -> None:
    order: list[str] = []

    async def drive(name: str, *, after: float) -> None:
        await asyncio.sleep(after)
        async with RunFiles(tmp_path).driving():
            order.append(name)
            await asyncio.sleep(0.2)
            order.append(f"{name} stopped")

    async def scenario() -> None:
        await asyncio.gather(drive("first", after=0), drive("second", after=0.05))

    asyncio.run(scenario())
    assert order == ["first", "first stopped", "second", "second stopped"]


def test_a_driver_that_was_killed_does_not_hold_its_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("msa.runtime.artifacts.HANDOVER_SECONDS", 0.2)
    script = (
        "import asyncio, sys\n"
        "from pathlib import Path\n"
        "from msa.runtime.artifacts import RunFiles\n"
        "async def main():\n"
        "    async with RunFiles(Path(sys.argv[1])).driving():\n"
        "        print('driving', flush=True)\n"
        "        await asyncio.sleep(60)\n"
        "asyncio.run(main())\n"
    )

    async def drive() -> None:
        async with RunFiles(tmp_path).driving():
            pass

    with subprocess.Popen(
        [sys.executable, "-c", script, str(tmp_path)], stdout=subprocess.PIPE, text=True
    ) as driver:
        assert driver.stdout is not None
        assert driver.stdout.readline() == "driving\n"
        with pytest.raises(AlreadyDriven):
            asyncio.run(drive())
        driver.kill()
        driver.wait()
        asyncio.run(drive())
