"""The README is also the project's page on PyPI, where a relative link leads nowhere: every
link is a full one, and one into this repository names a file that is still there."""

from __future__ import annotations

import re

from tests.support.scripts import ROOT

README = (ROOT / "README.md").read_text(encoding="utf-8")
HERE = re.compile(
    r"https://(?:github\.com/sairambabu979-sys/multistep-agent/(?:blob|tree)"
    r"|raw\.githubusercontent\.com/sairambabu979-sys/multistep-agent)/main/([^#]+)"
)


def targets() -> list[str]:
    return re.findall(r"\]\(([^)\s]+)\)", README) + re.findall(r'(?:src|href)="([^"]+)"', README)


def test_every_readme_link_works_outside_the_repository() -> None:
    assert len(targets()) > 10  # the patterns above still find them
    assert [t for t in targets() if not t.startswith("https://")] == []


def test_every_readme_link_into_this_repository_names_a_file_in_it() -> None:
    paths = [match[1] for t in targets() if (match := HERE.match(t))]
    assert "docs/guide.md" in paths
    assert [p for p in paths if not (ROOT / p).exists()] == []
