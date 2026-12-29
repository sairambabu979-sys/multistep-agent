"""Publishing an approved release again (ADR-024): against a real bare remote, offline."""

from __future__ import annotations

import asyncio
import json
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from msa.config import PublishConfig
from msa.core import RunState
from msa.core.ids import RunId
from msa.core.values import Phase, Publication, PublishMode
from msa.runtime import publishing
from msa.runtime.artifacts import RunFiles
from msa.runtime.clock import LogicalClock
from msa.runtime.interpreter import Interpreter
from msa.runtime.journal import SqliteJournal
from msa.runtime.release import PR_FILE
from msa.runtime.republish import CannotPublish, republish
from msa.runtime.simulation import Profile, SimulatedEnvironment, SimulationConfig, digest
from tests.support.factory import limits
from tests.support.llm import config as base_config

RUN = RunId("run-1")
BRANCH = "aegis/run-1"


def git(cwd: Path, *args: str) -> str:
    if (cwd / "HEAD").is_file() and (cwd / "objects").is_dir():
        done = subprocess.run(
            ["git", "--git-dir", str(cwd), *args],
            capture_output=True,
            text=True,
            check=True,
        )
    else:
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


class Setup:
    def __init__(self, tmp_path: Path) -> None:
        self.remote = tmp_path / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.remote)], check=True)
        self.repo = tmp_path / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "a.py").write_text("A = 1\n")
        git(self.repo, "add", "a.py")
        git(self.repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
        git(self.repo, "remote", "add", "origin", str(self.remote))
        self.commit = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "branch", BRANCH, self.commit)
        self.journal = SqliteJournal(tmp_path / "state" / "runs.db")
        self.files = RunFiles.for_run(tmp_path / "state", RUN)
        self.completed = self._complete()

    def _complete(self) -> RunState:
        environment = SimulationConfig(seed=0, profile=Profile.HAPPY)
        interpreter = Interpreter(
            self.journal, SimulatedEnvironment(environment), clock=LogicalClock()
        )
        state = asyncio.run(
            interpreter.start(
                run_id=RUN,
                task_digest=digest("t"),
                limits=limits(),
                environment=environment.model_dump(mode="json"),
            )
        )
        assert state.phase is Phase.COMPLETED
        return state

    def failed(self, mode: PublishMode = PublishMode.PUSH) -> RunState:
        """The completed run, as if its push had failed when it was approved."""
        bundle = self.files.put(json.dumps({"title": "Add a", "body": "Adds a."}))
        self.files.write(PR_FILE, "# Add a\n\nAdds a.\n")
        failed = Publication(mode=mode, branch=BRANCH, commit=self.commit, error="no network")
        return self.completed.model_copy(update={"publication": failed, "release": bundle})


@pytest.fixture
def setup(tmp_path: Path) -> Iterator[Setup]:
    made = Setup(tmp_path)
    yield made
    made.journal.close()


def again(setup: Setup, state: RunState, **kwargs: object) -> tuple[Publication, bool]:
    done = asyncio.run(
        republish(
            setup.journal,
            state,
            base_config(),
            files=setup.files,
            repo=setup.repo,
            by="ada",
            **kwargs,  # type: ignore[arg-type]
        )
    )
    return done.publication, done.attempted


def test_a_failed_push_is_pushed_and_journaled_once(setup: Setup) -> None:
    state = setup.failed()
    publication, attempted = again(setup, state)
    assert attempted
    assert publication.error is None
    assert publication.remote_branch == BRANCH
    assert git(setup.remote, "rev-parse", f"refs/heads/{BRANCH}") == setup.commit
    (attempt,) = setup.journal.publications(RUN)
    assert (attempt.attempt, attempt.principal, attempt.publication) == (1, "ada", publication)
    # Idempotent: the latest attempt succeeded, so nothing runs and nothing is recorded.
    assert again(setup, state) == (publication, False)
    assert len(setup.journal.publications(RUN)) == 1
    lines = [r for r in setup.files.records("releases.jsonl") if r["verdict"] == "republished"]
    assert [(r["attempt"], r["by"]) for r in lines] == [(1, "ada")]


def test_a_push_that_fails_again_is_recorded_and_can_be_tried_once_more(setup: Setup) -> None:
    state = setup.failed()
    git(setup.repo, "remote", "set-url", "origin", str(setup.remote.parent / "gone.git"))
    first, attempted = again(setup, state)
    assert attempted
    assert first.error is not None
    git(setup.repo, "remote", "set-url", "origin", str(setup.remote))
    second, attempted = again(setup, state)
    assert attempted
    assert second.error is None
    assert [a.publication.error is None for a in setup.journal.publications(RUN)] == [False, True]


def test_a_pull_request_is_opened_again_through_the_configured_opener(setup: Setup) -> None:
    opened: list[tuple[str, str]] = []

    class Stub:
        async def find(self, head: str) -> str | None:
            return None

        async def create(self, *, title: str, body: str, head: str, base: str) -> str:
            opened.append((head, title))
            return "https://github.com/o/r/pull/9"

    async def stub(_: PublishConfig, __: Path) -> publishing.PullRequests:
        return Stub()

    publication, attempted = again(setup, setup.failed(PublishMode.PR), pull_requests=stub)
    assert attempted
    assert publication.pr_url == "https://github.com/o/r/pull/9"
    assert opened == [(BRANCH, "Add a")]


def test_a_run_with_nothing_to_publish_is_refused(setup: Setup) -> None:
    with pytest.raises(CannotPublish, match="approved to stay local"):
        again(setup, setup.failed(PublishMode.LOCAL))
    live = setup.completed.model_copy(update={"phase": Phase.HUMAN_APPROVAL})
    with pytest.raises(CannotPublish, match="no approved release to publish"):
        again(setup, live)
    assert setup.journal.publications(RUN) == []
