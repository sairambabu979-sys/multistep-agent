# ADR-024: Publishing an approved release again

- **Status:** Accepted (2026-11-27)
- **Refines:** ADR-018 (push and pull requests after approval)

## Context

ADR-018 publishes a release after a person approves it, as `[publish].mode` or
`msa approve --publish` asks. A push or pull request that fails (no network, an expired
token, a remote that refuses) is recorded as the publication's `error`, and the run still
completes, because the release is committed either way. Until now nothing could finish the
job afterwards, short of pushing by hand.

A completed run is terminal. The core refuses every event for a terminal run
(`machine.py`): the exhaustive model check and the zero-survivor mutation gate both rest on
terminal states having no way out.

## Decision

1. **`msa publish <run>`** and **`POST /api/runs/<run>/publish`** (the approver role)
   publish an approved, completed run's release again, as its approval asked: the same
   mode, branch and commit, and the release's own title and PR text (`pr.md`).
2. **Idempotent.**
   - If the latest attempt succeeded, nothing runs, and the publication is returned as it
     is ("already published").
   - Otherwise `publishing.publish` runs again, which is idempotent too: the push is a
     no-op once the branch is on the remote (never forced), and an open pull request is
     found and reused.
3. **Journaled beside the run's history, not in it.**
   - Each retry is appended to a new journal table, `publications`: the run, the attempt
     number, when, who asked, and the resulting publication (schema v3, with a migration
     for SQLite and PostgreSQL).
   - The run's events and state are not touched, so the core's rule that a terminal run
     takes no events still holds.
   - The run view's `publication` is the latest attempt (else the run's own), and
     `publication_attempts` lists every retry. `releases.jsonl` gets a `republished` line.
4. **Refused, with the reason:**
   - a run that is not completed with an approved release;
   - a release approved to stay local, which has nothing to push;
   - a simulated run, which has no repository;
   - an unknown run.

## Consequences

- **A failed push no longer needs a person at a terminal with git.**
- **Two retries at once may both push**, which is safe since a push is never forced and is
  a no-op the second time. Both are recorded.
- **`state.publication` keeps what the run recorded.** Anything that wants the current
  answer reads the run view's `publication`, which the workbench's Release card now does.
- **Tests:**
  - against a real bare remote, a failed push is pushed, journaled once, and a second
    retry does nothing;
  - a push that fails again is recorded, and a later retry succeeds;
  - a PR retry goes through the configured opener;
  - local and unfinished runs are refused;
  - the journal numbers retries in order on both backends, and a v2 journal gains the
    table when opened;
  - the CLI and API refuse what they cannot publish, and the API allows approvers only.

## Rejected

- **A core event for the retry.** It would give terminal runs a way out. Every invariant
  and proof that relies on terminal states being final would have to change, for an action
  that changes nothing the run decided.
- **Failing the run instead of completing it when publishing fails.** ADR-018 chose to
  complete: the release is committed, and the run's work is done.
