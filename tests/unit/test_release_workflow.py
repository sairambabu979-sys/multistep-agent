""".github/workflows/release.yml: the properties of the one workflow that publishes."""

from __future__ import annotations

from typing import Any

from ruamel.yaml import YAML

from tests.support.scripts import ROOT

WORKFLOW: dict[Any, Any] = YAML(typ="safe").load(
    (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
)
JOBS: dict[str, Any] = WORKFLOW["jobs"]


def test_only_a_version_tag_can_publish() -> None:
    # ruamel reads the bare key `on` as the boolean True (YAML 1.1).
    triggers = WORKFLOW["on"] if "on" in WORKFLOW else WORKFLOW[True]
    assert triggers == {"push": {"tags": ["v*"]}}
    assert WORKFLOW["permissions"] == {"contents": "read"}


def test_the_upload_waits_for_the_checks_and_uses_trusted_publishing() -> None:
    publish = JOBS["publish"]
    assert publish["needs"] == "build"
    assert publish["environment"] == "pypi"  # where a required reviewer approves the upload
    assert publish["permissions"] == {"id-token": "write"}
    runs = [str(step.get("run", "")) for step in publish["steps"]]
    assert "uv publish --trusted-publishing always dist/*" in runs
    assert "secrets." not in str(WORKFLOW)  # no stored token


def test_the_build_checks_the_tag_and_the_installed_wheel() -> None:
    names = [step.get("name", "") for step in JOBS["build"]["steps"]]
    assert names.index("The tag names pyproject's version") < names.index(
        "Build the wheel and the sdist"
    )
    assert "The wheel installs and runs outside the repository" in names
    assert "id-token" not in str(JOBS["build"])
