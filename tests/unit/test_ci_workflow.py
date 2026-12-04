"""CI does each piece of work once (item: cut duplicate CI work).

- **Triggers:** a pull request runs on ``pull_request``, and main on ``push``. A push to a
  pull request's branch must not start a second run.
- **The heavy suite runs once,** on 3.13. 3.12 runs lint, types and the unit tests.
- **The journal contract, crash recovery and Temporal run in ``backends`` only.**
"""

from __future__ import annotations

from typing import Any

from ruamel.yaml import YAML

from tests.support.scripts import ROOT

WORKFLOW: dict[Any, Any] = YAML(typ="safe").load(
    (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
)
JOBS: dict[str, Any] = WORKFLOW["jobs"]
BACKENDS_ONLY = (
    "tests/chaos",
    "tests/integration/test_temporal.py",
    "tests/unit/runtime/test_temporal_activities.py",
    "tests/unit/runtime/test_journal.py",
)


def runs(job: str) -> list[str]:
    return [str(step.get("run", "")) for step in JOBS[job]["steps"]]


def test_a_change_runs_once_pull_requests_on_pull_request_and_main_on_push() -> None:
    # ruamel reads the bare key `on` as the boolean True (YAML 1.1); either way it is there.
    triggers: dict[str, Any] = WORKFLOW["on"] if "on" in WORKFLOW else WORKFLOW[True]
    assert triggers["push"] == {"branches": ["main"]}
    assert "pull_request" in triggers


def test_a_newer_push_cancels_a_pull_requests_run_but_not_mains() -> None:
    concurrency = WORKFLOW["concurrency"]
    assert "github.event.pull_request.number" in concurrency["group"]
    assert concurrency["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"


def test_the_heavy_suite_runs_once_on_313() -> None:
    check = JOBS["check"]
    assert "strategy" not in check  # no matrix: one job
    assert check["services"]["postgres"]["image"] == "postgres:17"
    (setup,) = [
        s for s in check["steps"] if str(s.get("uses", "")).startswith("astral-sh/setup-uv")
    ]
    assert setup["with"]["python-version"] == "3.13"
    (tests,) = [r for r in runs("check") if "pytest --cov" in r]
    assert {f"--ignore={path}" for path in BACKENDS_ONLY} <= set(tests.split())
    assert not any("model_check" in part for part in tests.split())  # the exhaustive check runs
    assert any("msa fsm check" in r for r in runs("check"))


def test_312_runs_lint_types_and_the_unit_tests_only() -> None:
    fast = JOBS["check-312"]
    assert "services" not in fast
    (setup,) = [s for s in fast["steps"] if str(s.get("uses", "")).startswith("astral-sh/setup-uv")]
    assert setup["with"]["python-version"] == "3.12"
    commands = runs("check-312")
    assert any("ruff check" in r for r in commands)
    assert any("mypy" in r for r in commands)
    (tests,) = [r for r in commands if "pytest" in r]
    assert tests.split()[2:4] == ["pytest", "tests/unit"]


def test_the_backends_job_is_where_the_journal_chaos_and_temporal_run() -> None:
    (tests,) = [r for r in runs("backends") if "pytest" in r]
    assert set(BACKENDS_ONLY) <= set(tests.split())
    assert JOBS["backends"]["env"]["MSA_TEST_TEMPORAL"] == "1"
