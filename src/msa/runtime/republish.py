"""Publish an approved release again: ``msa publish <run>`` and its API endpoint (ADR-024).

A release's push or pull request can fail after the release itself is committed: no
network, a token that expired, a remote that refused. ADR-018 records that as the
publication's error, and the run still completes. This retries it, for an approved,
completed run, as its approval asked: the same mode, branch and commit, the release's own
title and PR text.

- **Idempotent.** If the latest attempt succeeded, nothing runs and it is returned as is.
  If not, ``publishing.publish`` runs again, and it is idempotent too: the push is a no-op
  once the branch is on the remote, and an open pull request is found and reused.
- **Journaled.** The core refuses events for a terminal run, so each retry is recorded in
  the journal's ``publications`` table, append-only, with who asked and what happened. The
  run's own history is never touched.
"""

from __future__ import annotations

import json
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from msa.config import MsaConfig, PublishConfig
from msa.core.ids import RunId
from msa.core.state import RunState
from msa.core.values import Phase, Publication, PublishMode
from msa.runtime import publishing
from msa.runtime.artifacts import RunFiles
from msa.runtime.journal import SqlJournal
from msa.runtime.live import LiveEnvironment
from msa.runtime.release import PR_FILE

PullRequestsFor = Callable[[PublishConfig, Path], Awaitable[publishing.PullRequests]]


class CannotPublish(ValueError):
    """The run has no approved release that publishing could reach."""


@dataclass(frozen=True, slots=True)
class Republished:
    publication: Publication
    attempted: bool  # False: the latest attempt had already succeeded; nothing ran


def live_environment(journal: SqlJournal, run_id: RunId) -> LiveEnvironment:
    """What ``run_id`` was started with: its repository and state directory. A simulated
    run has neither, so it has nothing to publish."""
    try:
        return LiveEnvironment.model_validate(journal.environment(run_id))
    except ValidationError as exc:
        raise CannotPublish(
            f"run {run_id} is not a live run: it has no repository to publish"
        ) from exc


def latest(journal: SqlJournal, state: RunState) -> Publication | None:
    """The run's publication as it now stands: its latest retry, else the release's own."""
    attempts = journal.publications(state.run_id)
    return attempts[-1].publication if attempts else state.publication


def problem(state: RunState) -> str | None:
    """Why ``state`` has nothing to publish again, or None."""
    if state.phase is not Phase.COMPLETED or state.publication is None or state.release is None:
        return (
            f"run {state.run_id} has no approved release to publish (it is "
            f"{state.phase.value}): only a completed, approved run can be published"
        )
    if state.publication.mode is PublishMode.LOCAL:
        return (
            f"run {state.run_id} was approved to stay local: there is nothing to push. Its "
            f"branch is {state.publication.branch}"
        )
    return None


async def republish(
    journal: SqlJournal,
    state: RunState,
    config: MsaConfig,
    *,
    files: RunFiles,
    repo: Path,
    by: str,
    pull_requests: PullRequestsFor = publishing.pull_requests,
) -> Republished:
    """Publish ``state``'s release again, unless its latest attempt succeeded."""
    run_id = state.run_id
    if why := problem(state):
        raise CannotPublish(why)
    assert state.publication is not None  # problem() checked both
    assert state.release is not None
    current = latest(journal, state)
    if current is not None and current.error is None:
        return Republished(current, attempted=False)
    bundle = json.loads(files.get(state.release))
    settings = config.publish
    original = state.publication
    publication = await publishing.publish(
        Publication(mode=original.mode, branch=original.branch, commit=original.commit),
        repo=repo,
        config=settings,
        title=bundle["title"],
        body=files.read(PR_FILE) or bundle["body"],
        opener=lambda: pull_requests(settings, repo),
        secrets=[os.environ.get(settings.token_env, "")],
    )
    attempt = journal.record_publication(run_id, by=by, publication=publication)
    files.record(
        "releases.jsonl",
        {
            "verdict": "republished",
            "attempt": attempt,
            "by": by,
            "branch": publication.branch,
            "commit": publication.commit,
            "publication": publication.model_dump(mode="json"),
        },
    )
    return Republished(publication, attempted=True)
