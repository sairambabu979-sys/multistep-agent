# Guide

Everything the [README](../README.md) leaves out: how to run and answer a run, the HTTP API
and the workbench, how each part is built, how it is verified, the eval, and how to develop
it.

**Status.** The core workflow, every stage's executor, the human gates (plan, ruling,
release, unblock, pause), the skills registry and security policy, the CLI, and the HTTP
API with roles, a live event stream, an audit log and traces, and the web workbench are
built and tested end to end, with only the model scripted. The journal runs on SQLite or
PostgreSQL, and runs can be driven in-process or by Temporal
([ADR-017](adr/017-postgres-and-temporal.md)). After approval, a release can be pushed
and opened as a pull request ([ADR-018](adr/018-push-and-pull-requests.md)).
Repository commands can run in a container for a repository you do not trust
([ADR-019](adr/019-container-sandbox.md)). The security review audits the pinned
Python dependencies a change adds ([ADR-020](adr/020-dependency-audit.md)). Milestone
status is in [docs/PLAN.md §13](PLAN.md#13-milestones).

## Where it is meant to run

In production this is a command line tool you run on your own machine, against your own
repositories. The default local sandbox is for repositories you trust; for any other, use
the container backend (below). `msa serve` and the workbench stay on loopback. No hosted
deployment is provided or supported: no TLS, backups, alerting or total spend cap.

## The workflow

Twenty states, every transition validated by code (`src/msa/core/transitions.py`):

| Stage | What happens | No model? |
|---|---|---|
| CREATED | admission: budget and wall-clock ceilings, live runs per repository | yes |
| VALIDATING | the task holds no secret; preferences resolve; the repository has a commit | yes |
| CONTEXT | base commit and tree, worktrees, repository map | yes |
| PLANNING, PLAN_APPROVAL | the Planner; a person approves if `plan_gate = "human"` | |
| IMPLEMENTING | the Coder and the blind Tester in parallel, in separate worktrees | |
| STATIC_ANALYSIS | ruff, the format check, mypy, preference checks, the pytest-config guard | yes |
| UNIT_TESTING | the repository's tests; acceptance tests must fail before and pass after | triage only |
| INTEGRATION_TESTING | the integration suite, without network (`unshare -rn`) where possible | yes |
| SECURITY_REVIEW | secrets and insecure calls in added lines; dependency changes listed; vulnerable pinned additions (pip-audit) | yes |
| CODE_REVIEW, NEGOTIATION | the Reviewer, the author's moves, the arbitration ladder | |
| REWORK | the Coder or the Tester revises; every gate runs again on the new tree | |
| FINAL_VERIFICATION | the patch again: non-empty, in scope, no secret, every gate's record; the PR | yes |
| HUMAN_APPROVAL | a person approves, sends it back, or stops it; then a local branch | yes |
| COMPLETED, FAILED, CANCELLED | the outcome, published once | |
| PAUSED, BLOCKED | an operator paused, or the model API cannot be used; or a person must fix the environment or rule | |

The four gates are not negotiable: a security finding goes straight to rework. No agent can
approve, rule, unblock or resume anything: the core refuses any `agent:` principal. Time
spent waiting on a person does not count against the run's wall clock.

## Running it on your repository

Run the agent on a repository of your own (it needs `ANTHROPIC_API_KEY`):

```bash
uv run msa run --repo path/to/repo --task "Add a --verbose flag to the CLI"
```

The checkout is never modified. The work happens in git worktrees under `.msa/worktrees/`.
When every gate has passed, the run writes the pull request to `.msa/runs/<run>/pr.md`
(with `patch.diff` beside it) and waits for you. It lists any risks the Planner named, such
as an ambiguity in the task it had to resolve by guessing: no gate checks those, so you are
the one who judges them. Approve it, and it is committed onto the base commit as the
branch `aegis/<run>`, with `Approved-by:` naming you. By default nothing is pushed:

```bash
uv run msa approve <run>
```

To push the branch, or push it and open the pull request with `pr.md` as its body, set
`[publish].mode` to `"push"` or `"pr"` in `msa.toml`, or ask for it once (ADR-018):

```bash
uv run msa approve <run> --publish pr
```

The push uses your git credentials. The pull request uses `gh` if it is logged in,
otherwise the GitHub API with the token in `$GITHUB_TOKEN` (`[publish].token_env`); the
token is never written anywhere. A push or pull request that fails is recorded in the run
(`msa inspect <run>`, the API, the workbench's run view) and the release stays committed.
Once the cause is fixed, publish it again, as it was approved
([ADR-024](adr/024-publishing-again.md)):

```bash
uv run msa publish <run>
```

It does nothing once an attempt has succeeded, and each attempt is journaled with who asked.

```bash
uv run msa approve <run> --reject "rename the flag to --debug"
```

Whenever a run needs you, it parks, writes the question to `.msa/runs/<run>/question.md`,
and stops its clock until you answer. Besides the release, that is a plan gate (with
`plan_gate = "human"`), a dispute nothing objective could settle, or an environment problem
no agent can fix:

```bash
uv run msa rule <run> c0-1=upheld
```

```bash
uv run msa unblock <run> --note "started postgres"
```

Pause a run, and continue it later where it stopped:

```bash
uv run msa pause <run>
```

```bash
uv run msa resume <run>
```

Pausing or cancelling stops the work within a second or so, wherever it is going on (on
Temporal, within several). The interrupted step carries on when it is resumed, and the model
turns it already paid for are not bought again. If the model API cannot be used (no network,
an empty credit balance, a limit you set), msa retries for about 20 seconds, then pauses the
run itself and says why. Fix that, and resume. One process drives a run at a time: a second
`msa resume` is refused while the first is at work
([ADR-025](adr/025-interrupted-runs.md)).

Every answer is recorded with who gave it: `--by`, else `$MSA_BY`, else your login. The
`live run` workflow approves as `github:<login>`; set `MSA_BY=github:<your login>` to approve
under the same name locally.

## The HTTP API

`msa serve` exposes the same runs and gates over HTTP, on 127.0.0.1 by default, for the
workbench and any other client ([`src/msa/service`](../src/msa/service)). Every request but
`/api/health` needs a bearer token, and each route needs a role: **viewer** reads,
**operator** starts, pauses, resumes, cancels and unblocks, **approver** approves, sends
back, rules, aborts and publishes again, **admin** reads the audit log. A token names one person, who is
recorded on every event the API journals for them; a token cannot belong to an agent.

```bash
uv run msa tokens add grace --role approver
```

```bash
uv run msa serve
```

```bash
curl -H "Authorization: Bearer $TOKEN" localhost:8765/api/runs/<run>/stream
```

## The workbench

[`web/`](../web) is a Next.js, React, TypeScript and Tailwind app over that API, with
shadcn-style components vendored in `web/components/ui` (Radix tabs underneath):

- **Mission Control:** live runs, what waits on a person, run history, and starting a
  simulated run.
- **The run page** follows the run's event stream and refetches only what each event can
  change, polling slowly only while the stream is down (ADR-023). It has the agent
  timeline, the workflow graph drawn from the transition table with the run's path, the
  code diff, the Review and Negotiation Center, the test and gate dashboard, the pull
  request, and the actions the run is waiting for.
  The progress bar shows the stage the run is actually in ("stage 14 of 15: Human approval"),
  never an animation.
- **The Approval Center** lists every question for a person in one place.
- **Metrics** come from rollups the journal keeps on its runs table with every append: one
  query, however many runs there are (ADR-023).
- **The Preferences Studio** shows preferences with their origin, the security policy and
  the skills.

Light and dark themes follow the system unless you pick one. Everything works from the
keyboard, with a skip link and arrow-key tabs. Every page is checked with axe in both
themes. The token stays in the browser tab, and is gone when the tab closes.

```bash
uv run msa serve
```

```bash
cd web && npm ci && npm run dev
```

`/stream` sends each journaled event as a server-sent event (reconnect with `?after=`),
then `end`. Every change and every refused request goes to the audit log, without the
token. Traces (one span per effect, agent invocation and tool call) are printed with
`[observability] traces = "console"`.

## What exists today

**The core** (`src/msa/core`) is a pure function:

```python
step = start(RunStarted(...))         # -> Step(state, effects, edge)
step = transition(step.state, event)  # raises TransitionRejected for stale/duplicate/illegal events
state = replay(journal)               # fold the journal back into the exact same state
```

It performs no I/O and reads no clock or randomness, which a test enforces. Every transition:

- rejects events for effects that aren't pending, so delivery is idempotent;
- binds evidence to the git tree it checked, so stale test results can't finalize a change;
- funds LLM effects from disjoint budget reservations, so parallel work can't overspend;
- runs all invariants in production, not only in tests.

**The runtime** (`src/msa/runtime`) is the imperative shell:

- **The interpreter** launches pending effects, stamps each completion with the clock, and
  commits it to the journal before acting on it.
- **The journal** is append-only, with compare-and-set appends, snapshots,
  schema-versioned events, and upcasters.
  - It runs on SQLite (WAL, `synchronous=FULL`) or on PostgreSQL (`[journal].url`, with
    synchronous commits), and both pass the same contract and crash tests.
  - A PostgreSQL URL may not hold a password; libpq reads `PGPASSWORD` or `~/.pgpass`.
- **Temporal** (`msa.runtime.temporal`, optional) drives the same core as a durable
  workflow: effects are activities, people's answers are signals, and the journal stays the
  record. With `[temporal].address` set:
  - `msa worker` drives runs;
  - `--temporal` starts or hands runs over;
  - answers from the CLI and the API reach the workflow.
- **The simulator** answers every effect deterministically from `(seed, effect)`.

Crash semantics are in [ADR-007](adr/007-commit-point-and-crash-semantics.md).

**The LLM gateway** (`src/msa/llm`) runs one agent invocation as a bounded tool loop on the
Messages API ([ADR-008](adr/008-llm-gateway.md)):

- every request follows the model family's rules: adaptive thinking, explicit effort, a
  strict answer schema, strict tools, and no sampling parameters, forced `tool_choice` or
  prefill;
- the transcript is append-only by type, and the API is told to reject any edited history;
- each turn's `max_tokens` is planned so its worst case fits the remaining reservation, and
  refusal fallbacks are billed per attempt at each model's price;
- failures after the stream started, which the SDK cannot retry, are retried by the gateway;
- an API that still cannot be used pauses the run instead of failing it
  ([ADR-025](adr/025-interrupted-runs.md));
- paid turns are stored before use, so an invocation re-run after a crash replays them;
- the prompt cache lives an hour (`[api].cache_ttl`, `"1h"` or `"5m"`), so a long command,
  a gate or a person between two turns does not mean writing the prefix again. A 1-hour
  write costs 2× input and is priced so
  ([ADR-021](adr/021-prompt-cache-ttl.md));
- tool results are bounded. A `read_file` view is at most `[sandbox].view_limit_chars`
  (32,000) characters, and a view that is cut says which line to read on from. On
  invocations with tools, the API clears old tool results once a prompt passes 200,000
  tokens (`[api.context_management]`), and each turn records what was cleared
  ([ADR-022](adr/022-bounded-tool-results.md)).

Check a real connection (a two-turn tool round trip, well under a cent):

```bash
ANTHROPIC_API_KEY=... uv run msa llm ping
```

`--record PATH` also writes a cassette and `--replay PATH` answers from one offline; see
[`tests/cassettes/README.md`](../tests/cassettes/README.md).

**The agents** (`src/msa/agents`, `src/msa/runtime/live.py`,
[ADR-011](adr/011-first-slice-worktree-and-stand-ins.md)):

- the **Planner** reads the base tree with read-only tools and answers a typed `Plan`, with
  acceptance criteria a test can check;
- the **Coder** implements it in the run's worktree with every tool, and revises when a
  check fails;
- the **Tester** writes acceptance tests at the same time, in its own worktree at the base
  tree, so it never sees the implementation it is testing;
- **STATIC_ANALYSIS** runs ruff, the ruff format check, mypy and the preference checks on
  the head tree, every one of them, up to `[verify].concurrency` (3) at a time, and the
  failure report goes back to the Coder verbatim, in the same order every time;
- **UNIT_TESTING** proves the acceptance tests mean something: each must fail on the base tree
  and pass on the head; a failing test is rerun alone, and a flaky one is reported and sent
  back, never skipped; consistent failures are triaged to the Coder or the Tester; and a
  Tester revision that drops a check is refused
  ([ADR-012](adr/012-tester-and-evidence.md)). It stops early where the answer is
  known: an error in collection, a fixture or an import is not rerun, and once an
  acceptance test fails on the head the base tree is not run at all;
- **no test that did not run counts**: skipped, xfailed and uncollected acceptance tests
  are refused; they run in a pytest session of their own, under a pytest configuration the
  Coder may not change; and every check runs on exactly the files that will be delivered
  ([ADR-013](adr/013-evidence-integrity.md)).
- the **Reviewer** reads the change, never the Coder's reasoning, and raises findings
  only on lines the change touched (after a revision: lines the revision touched);
- **NEGOTIATION** has the Coder answer each finding (accept, rebut with evidence,
  counter, defer) and the Reviewer reply; a finding closes only by an accept or the other
  side's assent, and silence closes nothing;
- the **arbitration ladder** settles what is left, cheapest rung first: a repro test the
  Tester writes for correctness and security disputes (if it fails on the head tree, the
  finding is upheld and the test ships as a regression test), the preference store,
  "taste never blocks", and only then the Arbiter or a person
  ([ADR-014](adr/014-review-negotiation-arbitration.md));
- **INTEGRATION_TESTING** runs the integration suite in a network namespace of its own; a
  test that fails on the base tree too is not blamed on the change, and blocks for a person;
- **SECURITY_REVIEW** finds secrets and insecure calls (`eval`, shell commands, unpickling,
  unsafe YAML, TLS verification off) in the syntax tree of what the change adds, and lists
  every dependency manifest it touched. It audits the pinned Python dependencies the
  change adds with pip-audit, installed with msa, and a known vulnerability blocks; an
  audit that cannot run
  says why without blocking, and `[security].audit_command = []` turns it off
  ([ADR-020](adr/020-dependency-audit.md));
- the **Release Verifier** rebuilds the patch, checks it once more, and writes the PR;
  a person approves it ([ADR-015](adr/015-aegis-architecture.md)).

The harness, not an agent, turns the worktree into the tree hashes evidence is bound to.

**The tool layer** (`src/msa/tools`, [ADR-009](adr/009-tool-layer-and-local-sandbox.md))
is what agents act through: `read_file`, `search`, `edit`, `create_file`, `run` and
`git_diff`.

- Every path is resolved once and confined to the worktree, then opened component by
  component without following symlinks, so a symlink swapped in mid-call is refused.
- Writes are checked against the role's capability (ADR-006) on the *resolved* path, and
  land atomically.
- Commands are an allowlist with typed arguments, a scrubbed environment, rlimits, a
  timeout and an output cap.
- Refusals go back to the model as tool errors. Security refusals are also recorded for
  the operator.

The local sandbox is for trusted repositories: it confines paths, but it is not a network
or syscall boundary. For a repository you do not trust, set `[sandbox].backend =
"container"` ([ADR-019](adr/019-container-sandbox.md)). The agents' commands and the
test gates then run in a fresh Docker or Podman container each:
- the worktree is mounted, and nothing else is writable;
- `--network none`, a non-root user, every capability dropped;
- CPU, memory, process and time limits.

`[sandbox.container].image` must hold the repository's toolchain and dependencies, since
nothing is installed in a container without network. For example:

```dockerfile
FROM python:3.13-slim
COPY requirements.txt /tmp/
RUN pip install --no-cache-dir -r /tmp/requirements.txt pytest ruff mypy
```

With no usable runtime, a run stops before it starts.

**Preferences** (`src/msa/skills/preferences`, [ADR-010](adr/010-preferences.md)) are
your coding rules. Each one has a scope, an enforcement level (hard, soft, info or off) and,
where a linter can enforce it, a check. They come in layers, lowest first:

1. built-in defaults;
2. your user layer, `~/.config/msa/preferences.yaml`;
3. the repo layer, `.msa/preferences.yaml`;
4. `--pref <id>=<level>` for a single run.

Layers merge field by field, and a run fails in VALIDATING if two hard rules contradict each
other where both apply.

```bash
uv run msa prefs list
```

```bash
uv run msa prefs explain src/app.py:42
```

```bash
uv run msa prefs check
```

**Skills** (`src/msa/skills/registry.py`, [ADR-016](adr/016-skills-and-security-policy.md))
are versioned instructions for a role: how this repository writes migrations, say, with the
tools that takes and what it hands back. A role's skills join its system prompt and narrow
its tools. Versions are immutable, and a skill that extends another can only narrow it:

```bash
uv run msa skills add migrations.yaml
```

```bash
uv run msa skills show py.migrations
```

**The security policy** (`.msa/policy.yaml`) outranks every preference and every skill: a
locked preference keeps its enforcement whatever a layer or `--pref` says, and a forbidden
tool is never offered to that role. Skills, preferences and the policy all refuse to store
anything that looks like a secret.

```bash
uv run msa policy show
```

## How it's verified

| Layer | What it shows |
|---|---|
| Exhaustive model check | Every reachable state at the default limits, with an operator's pause offered in each (about 225k across 4 configurations): none stuck, all can still reach COMPLETED, every declared edge taken, and pause then resume returns to exactly the state paused |
| Crash recovery | Forked runs `SIGKILL` themselves up to three times at random boundaries. Each resumes to *exactly* the uninterrupted final state, and no journaled effect executes again. |
| Hypothesis stateful | Random interleavings, including overspend, deadlines, cancellation, redelivered and forged events. The journal replays exactly and survives a JSON round trip. |
| Property tests | Every run terminates and publishes exactly one outcome. Every journal prefix replays. Interpreted runs execute each effect exactly once. |
| Mutation testing | All 1,504 mutants of the core are caught: 1,501 killed, 3 timed out by hanging (zero-survivor gate, nightly) |
| Static analysis | Reachability and liveness over the declared transition graph (`msa fsm check`) |
| LLM request contract | Generated multi-turn scripts (parallel and sequential tools, pauses, mid-output fallbacks): every request is well-formed, the cached prefix never changes, `messages` only grows, nothing from a declined attempt is echoed |
| SDK adapter | A mock transport serving SSE streams pins paths, headers, error classes and mid-stream failures at the locked SDK version |
| Path confinement | Fuzzed hostile paths agree with a reference resolver and never read, write or change anything they must not. Every known escape is always tried. Each property was shown to fail with its defence removed. |
| Symlink race | About 100k atomic directory/symlink swaps per run while tools work through them. Several hundred calls per run hit the race window, and all are refused. |
| Preference merge laws | Associativity, identity, idempotence and right bias of the layer merge (Hypothesis) |
| Conflict soundness | Scope overlap never misses a path both scopes apply to. The test fails when the overlap rule is weakened. |
| End-to-end runs | I-01–I-10 and I-14–I-17 on a fixture repository: real admission, validation, worktrees, tool layer, ruff and pytest in the sandbox, every gate, repro tests, parking and `msa rule`, release approval and publishing to a branch, with only the model scripted. I-01's event sequence must match a golden file. |
| Definition-of-done run | One multi-file task through every stage ([docs/demo](demo/README.md)). The scripted Coder makes four deliberate mistakes, and each is caught by its own stage: a hard repository preference, a triaged acceptance test, `eval()` in security review, and a Reviewer finding accepted in negotiation. A real `SIGKILL` lands mid-revision; the resumed run re-executes nothing already journaled, replays the revision's paid turns, and ends on an approved branch whose PR lists every gate's evidence and what was caught. CI runs it again with the container sandbox: every ruff and pytest command in a fresh container with no network, and the same verdict at every gate. |
| Interrupted runs | Whole runs paused in the middle of a step, by an operator, a dropped network and an empty credit balance. Each completes when resumed, with every model turn bought once and every token counted. A second process that tries to drive a run at work is refused. |
| PostgreSQL journal | The journal contract tests, the crash-recovery suite and the API tests run on PostgreSQL too (CI's `backends` and `check` jobs, against `postgres:17`), plus a race between two connections in which exactly one append must win |
| Temporal driver | Tested against Temporal's test server (CI's `backends` job). A Temporal-driven run must end in exactly the interpreter's state (three seeds, both journals), and its history must replay deterministically. It must park on signals, honor a cancel, pause when the model API cannot be used, and never run a step twice at once when a pause is resumed straight away. A worker SIGKILLed mid-effect must hand the run to another without re-running anything journaled. The API and the CLI start, answer and complete runs on it. |
| Stages without a model | Each on a real worktree: a suite the change broke goes to the Coder, one broken before the run blocks; an isolated suite cannot reach the network; secrets block without being repeated; publishing is idempotent and never moves someone else's branch. Hand mutants of each rule were shown to fail these tests. |
| Negotiation rules | Silence never closes a finding, only the other side's assent closes a contested one, and admission never widens a finding's scope (Hypothesis) |
| The workbench | Unit tests of progress, the diff and stream parsers, and the approval panel's role gating (Vitest). End to end, the real workbench drives a real `msa serve` (Playwright) to approve a release, rule on a dispute and follow the run to the end, from the keyboard, with axe finding no serious or critical WCAG 2.1 AA violation on any page in either theme. |
| Dependency audit | Every locked Python dependency, dev tools and extras included, is checked against PyPI's advisory data (`make audit`, CI's `audit` job), and the workbench's production npm dependencies with `npm audit` |
| Network isolation | CI lets unprivileged users create network namespaces, which Ubuntu 24.04 refuses by default, and then requires them (`MSA_REQUIRE_NETNS=1`): an agent command and an integration suite must each fail to reach the network, and a runner that cannot isolate fails those tests instead of skipping them. Before this, CI skipped both. |
| Live crash | The `live run` workflow SIGKILLs the real-model run's whole process tree once its journal reaches a given seq, then resumes it with `msa resume`. Its summary fails the job if any effect the journal had answered before the kill started again, model call or not: every effect start is logged durably before it runs (`effects.jsonl`). It lists the turns the resumed invocations replayed instead of buying them again. The same kill, from outside, lands while the unit-test stage's pytest runs in the sandbox, and the resumed run completes (`tests/integration/test_crash_mid_command.py`). A kill that missed the sandboxed pytest was shown to fail that test. |
| Security checklist | [SECURITY.md](../SECURITY.md) maps each threat to its control and the test that proves it, and names what is still open. A unit test fails if any test it cites stops existing, or if a row without one is not labelled a gap or an accepted risk. |
| README quickstart | CI's `quickstart` job runs every keyless command of [Try it](../README.md#try-it) as written, on a fresh runner with no cache. A unit test runs the same commands in process and requires the simulated run to complete. |
| Contracts | Core purity (AST allowlist), schema completeness, `docs/fsm.md` freshness, layering (`import-linter`), only `msa.llm` imports the SDK, no credential in any cassette |

## The eval (PLAN §11)

Every part of the system has to earn its cost on an eval. A part that doesn't gets turned
off by default. `evals/` holds the corpus:
- **Tasks:** 20 hand-built ones on four small base repositories (8 bug fixes, 6 features,
  4 refactors, and 2 traps: an ambiguous spec and a task that cannot be done offline).
- **Hidden tests:** each task to resolve has tests the agents never see.
- **Reference solutions:** each also has a solution laid over its base repository.
- **The rule:** `evals/decision.toml` is the decision rule, registered before the first
  paid run.

```bash
uv run msa eval check                      # every task is fit to score; spends nothing
uv run msa eval run --repeats 3 --max-total-usd 120  # arms B and D, 3 times, real model
uv run msa eval report .msa/evals          # the metrics, and what the rule decides
```

- **What check proves.** A task is fit to score only if, on its base repository and with
  its reference:
  - the static gate (ruff, ruff format and mypy, with the system's own command lines)
    passes;
  - the repository's visible tests pass;
  - the hidden tests fail on the base, and all pass with the reference.

  All 20 are fit. Tests show the check failing a task with nothing to do, a reference that
  resolves nothing, and a reference the gate rejects.
- **How run scores.** Each (task, arm) is one live run on a fresh copy of the base
  repository, with the same interpreter as `msa run`. It escalates to the Arbiter, since
  nobody is there. A run that reaches HUMAN_APPROVAL has delivered. Its tree is exported and
  scored by the hidden tests in the sandbox, without network. So a change the run's own
  gates accepted can still be delivered and not resolved, which a test shows with a fix that
  passes the Tester's test but not the hidden ones.
- **Resuming, retries and caps.** Results are appended to `results.jsonl` as each run
  finishes, so a rerun resumes without paying twice. A run that raises (the harness, the
  model client or the scoring broke) is recorded as an error, not evidence, and tried once
  more, so one broken run doesn't leave an arm short of the 54 results the rule needs. Its
  spend, from its model calls' records, stays in the results and counts against
  `--max-total-usd`, which stops new runs once that much is spent.
- **Comparing effort levels.** Each role's effort is set in `msa.toml`
  (`[models.roles]`). `--effort ROLE=EFFORT` (repeatable) changes it for one run, on both
  `msa run` and `msa eval run`.
  - **Recorded:** a run journals each role's effort when it starts, so a resume keeps it.
    Every line of `invocations.jsonl` records the model and effort it was asked at, the
    run report shows it, and each eval result has an `efforts` field.
  - **A Coder `high`-against-`xhigh` comparison** runs the same tasks twice, into separate
    directories:

    ```bash
    uv run msa eval run --arm D --repeats 3 --max-total-usd 60 --effort coder=high --out .msa/evals/coder-high
    uv run msa eval run --arm D --repeats 3 --max-total-usd 60 --effort coder=xhigh --out .msa/evals/coder-xhigh
    uv run msa eval report .msa/evals/coder-high
    uv run msa eval report .msa/evals/coder-xhigh
    ```

  - **Why separate directories:** results resume by (task, arm, repeat), so two efforts
    written to one directory would count as one.
  - **What to compare:** the resolution rate, then the cost per *resolved* task, not per
    run. A cheaper effort that resolves fewer tasks is not cheaper. Then compare tokens,
    revisions and wall time.
  - **It spends real money.** Each run is capped by `--budget-usd`, and the whole
    comparison by `--max-total-usd`. `evals/decision.toml` decides between arms. An effort
    comparison is read by a person.
- **Arms.** B is every stage, with the Reviewer as a pass-through stand-in. D is the full
  system. PLAN §11's arms A (no Tester) and C (the author must accept every finding)
  were dropped: the registered rule compares D with B.
- **Arm CC: Claude Code alone.** `--arm CC` runs Claude Code headless (`claude -p --bare`)
  on the same task text, a fresh copy of the same repository, the same model and the same
  budget per run, then scores what it left in the working tree with the same hidden tests.
  It needs Claude Code installed (or `$MSA_CLAUDE` set to it); the eval workflow installs
  a pinned version when CC is among its arms. The report shows it as a column beside B and
  D; `decision.toml` does not judge it, so the comparison is read by a person. What is not
  equal, so it is read fairly: Claude Code's commands have network and AEGIS's do not, it
  runs at its own effort, its spend is its own estimate, and a trap task is judged from its
  final message since it writes no plan (`src/msa/evals/claude_code.py`).
- **What report measures.**
  - Per arm: resolve rate (overall and by kind), cost per resolved task, wall clock,
    revisions, negotiation rounds, a false-blocker proxy, PLAN §4's degenerate-negotiation
    flags, and the cache hit rate.
  - The decision: it applies `decision.toml`. Arm D stays enabled only if it gains 10
    points of resolve rate, a one-sided exact paired test (McNemar) gives p ≤ 0.05, and it
    costs no more than twice as much per resolved task, over 54 results per arm (every task
    three times). On one pass of 18 tasks, no gain under 28 points could pass the test.
  - For a person: whether each trap's plan named the real problem, and the findings the
    system acted on, so reviewer precision can be judged.
- **The workflow.** The `eval` workflow runs it on demand, with a cap per run and on the
  whole eval, after `msa eval check`. It stops the spending command after five hours so the
  report and checkpoint can upload before GitHub's six-hour job limit. To continue, dispatch
  it again with the previous run's ID and the same commit, arms, tasks, caps and repeats.
  The saved results are restored; their spend counts toward the total cap, and completed
  runs are not repeated.

No paid eval has run yet.

## Develop

```bash
make check      # lint, mypy --strict, architecture contracts, FSM analysis, tests, coverage gates
```

```bash
make nightly    # 10,000 Hypothesis examples per property, 100 crash trials, mutation testing
```

```bash
make mutation   # mutation-test the core; fails if any mutant survives
```

```bash
make docs       # regenerate docs/fsm.md and schemas/msa.schema.json
```

```bash
make changelog  # regenerate CHANGELOG.md from commit subjects
```

Settings (model ids, efforts, beta flags, prices, limits, journal path) live in
[`msa.toml`](../msa.toml); check them with `uv run msa config check`. Commit subjects follow
[Conventional Commits](https://www.conventionalcommits.org/), checked by a `commit-msg`
hook (`uv run --with pre-commit pre-commit install`) and in CI.
