# multistep-agent (AEGIS)

A multi-agent coding system that turns a request into a pull request a person approves,
where no agent grades its own work. A Planner plans, a Coder codes, a Tester who never sees
the code writes the tests, fixed gates decide what a tool can decide, a Reviewer argues
with the Coder until a test or an Arbiter settles it, and only a person can approve.

It is a personal project about one question: what does it take to trust a change an AI
wrote? Each part below exists to stop one way that goes wrong, and the evidence for each is
linked.

<p align="center">
  <img src="https://raw.githubusercontent.com/sairambabu979-sys/multistep-agent/main/docs/demo/run.svg" alt="The demo run: each stage in turn, with the four planted mistakes caught by static analysis, the Tester's tests, security review and the Reviewer, then approved by a person">
</p>

The demo above is [one full run](https://github.com/sairambabu979-sys/multistep-agent/blob/main/docs/demo/README.md) of a four-file task, with the model
scripted so it plants four mistakes. Each is caught by the stage built for it, and the run
is killed mid-revision and resumes without redoing any finished work. Everything except the
model is real: git, the sandbox, ruff, mypy, pytest, the security scan and the journal.
CI runs it on every change.

## How it works

```mermaid
flowchart LR
    R["Request"] --> P["Planner"]
    P --> C["Coder"]
    P --> T["Tester<br/>(never sees the code)"]
    C --> G{"Gates<br/>lint, types, tests,<br/>no-network tests, security"}
    T --> G
    G -- "fail" --> W["Rework"]
    W --> G
    G -- "pass" --> V["Reviewer"]
    V -- "finding" --> N["Negotiation<br/>repro test, then Arbiter"]
    N -- "upheld" --> W
    N -- "settled" --> F["Release Verifier"]
    V -- "nothing blocking" --> F
    F --> H(["A person approves"])
    H --> B["Branch or pull request"]
```

Underneath is a pure, event-sourced state machine: twenty states, every transition checked
in code, every step written to a journal before it is acted on. A crashed run resumes where
it stopped and does not pay for a model call twice. The full table of stages is in the
[guide](https://github.com/sairambabu979-sys/multistep-agent/blob/main/docs/guide.md#the-workflow), and the generated diagram in [docs/fsm.md](https://github.com/sairambabu979-sys/multistep-agent/blob/main/docs/fsm.md).

## Why each part exists

| Part | What it does | What goes wrong without it |
|---|---|---|
| **Planner** | Reads the repository read-only and writes a plan with acceptance criteria a test can check, and the risks it had to guess about | Code written before the task is understood, and guesses nobody is told about |
| **Coder** | Implements the plan in its own git worktree, and revises when anything fails | |
| **Tester** | Writes acceptance tests from the plan, in a separate worktree, at the same time. Each test must fail before the change and pass after it | The author grading its own work, and tests that pass whatever the code does |
| **Gates** | ruff, mypy, unit tests, the integration suite with no network, and a scan of added code for secrets and unsafe calls. No model involved, and a security finding is not negotiable | A model's opinion where a tool can give a definite answer |
| **Reviewer** | Reads the diff, never the Coder's reasoning, and raises findings only on changed lines | Problems no test expresses, like a design that breaks a stated rule |
| **Negotiation** | The Coder accepts or argues each finding. What stays disputed goes to a repro test, then the Arbiter, then a person | A Coder giving in to a wrong finding, or two agents arguing forever |
| **Release Verifier** | Rebuilds the patch, checks it again, and writes the PR with every gate's evidence | Shipping something other than what was tested |
| **A person** | Approves, sends it back, or stops it. The core refuses approval from any agent | An agent approving its own work |
| **The journal** | Records every step before acting on it | A crash losing work, or paying again for finished model calls |

## What it has shown with the real model

Thirteen runs on small tasks, each capped at $5. Several planted a bug or a review finding on
purpose, to see whether the stage meant to catch it would. [Full record](https://github.com/sairambabu979-sys/multistep-agent/blob/main/docs/live-runs.md).

| Run | Cost | What happened |
|---|---|---|
| live-1 | $0.53 | Unit tests caught a bug in the Tester's own test, and the Tester fixed it |
| live-2 | $0.40 | Killed mid-run and resumed: no finished model call ran again |
| live-3 | $0.64 | The Coder noticed the CSV writer did not quote commas, and fixed it |
| live-4 | $1.03 | Killed mid-run: no finished step of any kind ran again |
| live-5 | $0.27 | The same planted bug as live-6, on older code, with the same result |
| live-6 | $0.25 | First real review findings. **The planted bug was not caught**: the task never ruled it out |
| live-7 | $0.55 | A planted bug was caught by the Tester's tests and fixed by the Coder |
| live-8 | $0.58 | A planted performance bug was caught by the Tester's tests, which small offline tests miss |
| live-9 | $0.57 | First real negotiation: a false blocking finding was argued and withdrawn |
| live-10 | $0.64 | A repro test disproved a false finding, and the Arbiter dismissed another |
| live-11 | $0.60 | A true finding was upheld by a failing repro test, fixed, and released by a person |
| live-12 | $0.48 | Killed while the Coder worked: it carried on from its fifth of eight turns |
| live-13 | $0.66 | Killed while the Tester worked: it carried on from its eleventh of thirteen turns |

## Where it falls short

- **No measured success rate yet.** The [eval](https://github.com/sairambabu979-sys/multistep-agent/blob/main/docs/guide.md#the-eval-plan-11) (20 tasks
  with hidden tests, and a rule for judging the Reviewer written before any results) has
  not been run. Thirteen runs show the parts work; they do not show how often it gets a task
  right.
- **The Reviewer has not yet caught a real bug on its own.** The real defects in live-7 and
  live-8 were caught by the Tester's tests. The review findings that led to a fix (live-11)
  were planted, and negotiation has run with the real model only against planted findings.
- **The PR description overclaimed twice** (live-6 and live-11). Both were fixed, and both
  show the writer of a summary needs checking as much as the code does.
- **Python only.** The repository needs a `.venv` with pytest, and `msa config init` turns
  on only the static checks its code already passes.
- **Slower and more expensive than one agent.** Every revision runs every gate again, up to
  four revisions.
- **Local only.** There is no hosted service, and the default sandbox is not a security
  boundary: use the container backend for code you do not trust.

## Compared with Claude Code on its own

Claude Code can already take a request, write the code, run the tests and open a PR. AEGIS
is not trying to beat it at that. What it adds is structure that a single agent only has if
you set it up every time:

| | Claude Code alone | AEGIS |
|---|---|---|
| Who writes the tests | The agent that wrote the code | A Tester that never sees the code |
| What decides pass or fail | The agent, unless you add hooks | Fixed gates in code; security findings cannot be argued away |
| A disagreement about the code | No second opinion unless you ask | Reviewer, repro test, Arbiter, then a person |
| Who approves | You, however you choose to check | Only a person, and the record says who |
| Languages and tasks | Any, interactively | Python repositories, one task to one PR, unattended |
| Speed and flexibility | Much better | Slower: every stage, every revision |
| Measured on the same tasks | Not yet | Not yet |

The last row is built but not yet run: `msa eval run --arm CC` puts Claude Code alone through
the eval's 20 tasks with the same model and budget, scored by the same hidden tests
([how it differs](https://github.com/sairambabu979-sys/multistep-agent/blob/main/docs/guide.md#the-eval-plan-11)).

## Install

Install the command from [PyPI](https://pypi.org/project/multistep-agent/) with
[uv](https://docs.astral.sh/uv/) (Python 3.12 or newer):

```text
uv tool install multistep-agent
```

To upgrade, or to replace a copy installed from GitHub, add `--upgrade`. Without it, uv keeps
the version already installed:

```text
uv tool install --upgrade multistep-agent
```

Then, in the directory you will run it from, write a settings file fitted to the repository
you want it to work on:

```text
msa config init --repo path/to/repo
```

`--repo` points the sandbox at the repository's own `.venv`, and turns on only the static
checks (ruff, the format check, mypy) that its committed code passes today. A check the code
already fails would fail every run, whatever the agents did. It runs them on a copy of the
last commit, so nothing is written into your checkout. What the repository needs:

- **git,** with at least one commit. Runs work in worktrees under `.msa/`, never in your
  checkout.
- **Python, with a `.venv`** holding its dependencies and pytest. Agent commands run without
  network, so nothing can be installed during a run. Without a `.venv`, set
  `[sandbox].launcher` in `msa.toml` to the Python that has them.
- **Tests pytest can run.** The Tester adds acceptance tests under `tests/acceptance/`.

For a repository you do not trust, use the container backend (below). `msa config check`
shows what the file configures. `msa run` needs `ANTHROPIC_API_KEY`, and spends real money,
up to `[limits].budget_usd` per run ($5 by default).

## Try it

From a clone of this repository, with [uv](https://docs.astral.sh/uv/). Preference commands
also require [ripgrep](https://github.com/BurntSushi/ripgrep) to validate regex checks when
loading them.

```bash
uv sync
```

```bash
uv run msa simulate --seed 21 --run-id demo
```

```bash
uv run msa inspect demo --at 9
```

```bash
uv run msa replay demo
```

`simulate` prints one line per committed transition. With this seed the change fails static
analysis, unit tests and integration tests once each, gets blocked and unblocked, and is then
approved and published. `inspect --at` shows the state as of any past event (event 9 is the
first rework). `replay` re-folds the whole journal from scratch and checks every snapshot
against it. Interrupt a run with Ctrl-C and `msa resume <run>` continues it: completed
effects are never executed again.

Run the agent on a repository of your own (it needs `ANTHROPIC_API_KEY`):

```bash
uv run msa run --repo path/to/repo --task "Add a --verbose flag to the CLI"
```

The checkout is never modified. When every gate has passed, the run writes the pull request
to `.msa/runs/<run>/pr.md` and waits for you to approve it with `uv run msa approve <run>`.
The [guide](https://github.com/sairambabu979-sys/multistep-agent/blob/main/docs/guide.md#running-it-on-your-repository) covers the rest.

## Go deeper

- [Guide](https://github.com/sairambabu979-sys/multistep-agent/blob/main/docs/guide.md): running it on your repository, answering a run, the HTTP API and
  the web workbench, how each part is built, how it is verified, the eval, and development.
- [Live runs](https://github.com/sairambabu979-sys/multistep-agent/blob/main/docs/live-runs.md): every run with the real model, in full.
- [Design](https://github.com/sairambabu979-sys/multistep-agent/blob/main/docs/PLAN.md) and [decision records](https://github.com/sairambabu979-sys/multistep-agent/tree/main/docs/adr).
- [Security checklist](https://github.com/sairambabu979-sys/multistep-agent/blob/main/SECURITY.md): each threat, its control, and the test that proves it.

## Security

Report a vulnerability privately; see [SECURITY.md](https://github.com/sairambabu979-sys/multistep-agent/blob/main/SECURITY.md).

## License

[MIT](https://github.com/sairambabu979-sys/multistep-agent/blob/main/LICENSE).
