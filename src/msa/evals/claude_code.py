"""Arm CC: Claude Code on its own, scored by the same hidden tests (``--arm CC``).

The comparison the README's table leaves open. Each run gives Claude Code what an AEGIS run
gets: the same task text, a fresh copy of the same base repository, the same model
(``[models].default``) and the same budget per run (``--max-budget-usd``). Then it scores
what Claude Code left in the working tree with the same hidden tests, in the same sandbox.
Nothing of AEGIS runs: no plan, no separate Tester, no gates, no review, no approval.

Claude Code runs headless and alone: ``claude -p --bare`` (no CLAUDE.md, hooks, skills or
MCP servers of whoever runs it), every permission (``bypassPermissions``, in a throwaway
copy), no saved session, JSON output for its spend. Set ``$MSA_CLAUDE`` to run another
``claude`` than the one on the PATH.

What is not equal, so the report can be read fairly:

- its commands have network; AEGIS's agent commands and test gates have none;
- it runs at Claude Code's own effort; AEGIS sets an effort per role (``[models.roles]``);
- its spend is Claude Code's own estimate (``total_cost_usd``), which its docs say can
  differ from the bill; AEGIS's comes from each response's usage at ``msa.toml``'s prices;
- a trap task (``expect = "flag"``) is judged by a person from its final message, kept in
  ``plan_risks``, since it writes no plan.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from msa.config import MsaConfig
from msa.evals.corpus import Task, export_tree, materialize
from msa.evals.scoring import hidden_tests
from msa.lines import split_lines
from msa.tools.sandbox import reap

ARM = "CC"
DESCRIPTION = "Claude Code alone (claude -p): same task, model, budget and hidden tests"
CLAUDE_ENV = "MSA_CLAUDE"
PHASE = "CLAUDE_CODE"
PROMPT = (
    "{task}\n\n"
    "This is a Python repository. Run its tests with `python -m pytest`. Make the change in "
    "this working tree: it is scored as you leave it, by tests you cannot see."
)
# Kept out of the delivered tree, like the caches materialize() leaves out.
IGNORED = ("__pycache__/", ".pytest_cache/", ".mypy_cache/", ".ruff_cache/", ".claude/")
FINAL_MESSAGE_CHARS = 4000
INTERRUPT_GRACE_SECONDS = 5
KILL_GRACE_SECONDS = 1


def claude() -> str | None:
    """The Claude Code command this arm runs, or None if there is none."""
    chosen = os.environ.get(CLAUDE_ENV) or "claude"
    return shutil.which(chosen)


def unavailable() -> str | None:
    """Why arm CC cannot run here, or None."""
    if claude() is None:
        return (
            "arm CC runs Claude Code: install it (npm install -g @anthropic-ai/claude-code) "
            f"or set ${CLAUDE_ENV} to its path"
        )
    return None


def command(task: Task, settings: MsaConfig, budget_usd: float, program: str) -> list[str]:
    return [
        program,
        "-p",
        PROMPT.format(task=task.text),
        "--bare",
        "--output-format",
        "json",
        "--permission-mode",
        "bypassPermissions",
        "--no-session-persistence",
        "--model",
        settings.models.default,
        "--max-budget-usd",
        f"{budget_usd:.2f}",
    ]


async def run_claude_code(
    task: Task,
    settings: MsaConfig,
    workdir: Path,
    *,
    budget_usd: float,
    repeat: int = 0,
) -> dict[str, Any]:
    """One run of Claude Code on ``task``, as the fields of an eval ``Result``."""
    program = claude()
    record: dict[str, Any] = {
        "task": task.id,
        "kind": task.kind,
        "expect": task.expect,
        "arm": ARM,
        "repeat": repeat,
        "run_id": f"eval-{task.id}-{ARM}-{repeat}",
    }
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    repo = materialize(task, workdir / "repo")
    (repo / ".git" / "info" / "exclude").write_text("\n".join(IGNORED) + "\n", encoding="utf-8")
    base = _git(repo, "rev-parse", "HEAD^{tree}")
    started = time.monotonic()
    failed = {
        "phase": "none",
        "outcome": None,
        "delivered": False,
        "resolved": None if task.expect == "flag" else False,
    }
    if program is None:
        return record | failed | {"error": unavailable()}
    env = dict(os.environ)
    # `python` is the interpreter msa runs on, which has pytest, as AEGIS's sandbox does.
    env["PATH"] = os.pathsep.join([str(Path(sys.executable).parent), env.get("PATH", "")])
    timeout = settings.limits.wall_clock_minutes * 60
    try:
        process = await asyncio.create_subprocess_exec(
            *command(task, settings, budget_usd, program),
            cwd=repo,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,  # its own process group, so a kill reaches every child
        )
        communicating = asyncio.create_task(process.communicate())
        try:
            out, err = await asyncio.wait_for(asyncio.shield(communicating), timeout)
        except TimeoutError:
            timed_out = True
            # Claude Code emits a final JSON result (including spend) on SIGINT. Signal only
            # it first; its child commands are still stopped with the process group below.
            with contextlib.suppress(ProcessLookupError):
                process.send_signal(signal.SIGINT)
            try:
                out, err = await asyncio.wait_for(
                    asyncio.shield(communicating), INTERRUPT_GRACE_SECONDS
                )
            except TimeoutError:
                _kill_group(process.pid)
                try:
                    out, err = await asyncio.wait_for(
                        asyncio.shield(communicating), KILL_GRACE_SECONDS
                    )
                except TimeoutError:
                    communicating.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await communicating
                    out, err = b"", b""
        else:
            timed_out = False
        finally:
            # Also whatever it left running: a test it started, a server, a shell. One that
            # kept a pipe open would otherwise keep this run waiting past its wall clock.
            _kill_group(process.pid)
            await reap(process)
    except OSError as exc:
        wall = time.monotonic() - started
        return record | failed | {"wall_seconds": wall, "error": f"{type(exc).__name__}: {exc}"}
    wall = time.monotonic() - started
    report = _report(out)
    spend = _spend(report)
    if report is None and not timed_out:
        detail = (err or out).decode("utf-8", "replace").strip()[-500:]
        return record | failed | spend | {"wall_seconds": wall, "error": f"no JSON: {detail}"}
    try:
        return (
            record
            | spend
            | await _score(
                task,
                settings,
                workdir,
                repo=repo,
                base=base,
                report=report,
                wall=wall,
                timed_out=timed_out,
            )
        )
    except Exception as exc:  # the eval goes on; what Claude Code spent still counts
        return (
            record
            | failed
            | spend
            | {"wall_seconds": wall, "error": f"{type(exc).__name__}: {exc}"}
        )


async def _score(
    task: Task,
    settings: MsaConfig,
    workdir: Path,
    *,
    repo: Path,
    base: str,
    report: dict[str, Any] | None,
    wall: float,
    timed_out: bool,
) -> dict[str, Any]:
    """Commit what Claude Code left, then score it with the task's hidden tests."""
    head = _commit_all(repo)
    delivered = head != base
    fields = {
        "phase": PHASE,
        "outcome": _outcome(report, timed_out, delivered),
        "delivered": delivered,
        "wall_seconds": wall,
        "plan_risks": _final_message(report),
    }
    if task.expect != "resolve" or not delivered:
        return fields | {"resolved": None if task.expect == "flag" else False}
    tree = export_tree(repo, head, workdir / "delivered")
    score = await hidden_tests(task, tree, settings.sandbox, workdir / "junit" / "hidden.xml")
    return fields | {
        "resolved": score.ok,
        "hidden_passed": score.passed,
        "hidden_failed": list(score.failed),
        "hidden_error": score.error,
        "hidden_isolated": score.isolated,
    }


def _report(out: bytes) -> dict[str, Any] | None:
    """Claude Code's JSON result: the last line of its output that parses as an object."""
    for line in reversed(split_lines(out.decode("utf-8", "replace"))):
        try:
            parsed = json.loads(line)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _spend(report: dict[str, Any] | None) -> dict[str, Any]:
    if report is None:
        return {}
    usage = report.get("usage") or {}
    cache_read = int(usage.get("cache_read_input_tokens") or 0)
    return {
        "spend_usd": float(report.get("total_cost_usd") or 0.0),
        "input_tokens": int(usage.get("input_tokens") or 0)
        + int(usage.get("cache_creation_input_tokens") or 0)
        + cache_read,
        "output_tokens": int(usage.get("output_tokens") or 0),
        "cache_read_tokens": cache_read,
    }


def _outcome(report: dict[str, Any] | None, timed_out: bool, delivered: bool) -> str | None:
    if timed_out:
        return "timed out: the run's wall clock ([limits].wall_clock_minutes)"
    assert report is not None
    if report.get("is_error"):
        reason = report.get("terminal_reason") or report.get("subtype") or "error"
        return f"claude code: {reason}"
    return None if delivered else "claude code changed nothing"


def _final_message(report: dict[str, Any] | None) -> list[str]:
    text = str((report or {}).get("result") or "").strip()
    return [text[:FINAL_MESSAGE_CHARS]] if text else []


def _kill_group(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pid, signal.SIGKILL)


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def _commit_all(repo: Path) -> str:
    """The tree of whatever Claude Code left in the working tree, committed (it may have
    committed some of it itself)."""
    _git(repo, "add", "--all")
    _git(
        repo,
        "-c",
        "user.name=msa-eval",
        "-c",
        "user.email=msa-eval@localhost",
        "commit",
        "--allow-empty",
        "-qm",
        "claude code",
    )
    return _git(repo, "rev-parse", "HEAD^{tree}")
