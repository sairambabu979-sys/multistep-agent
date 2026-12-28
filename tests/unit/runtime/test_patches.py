"""msa.runtime.patches: nothing a change holds can keep an added line from the reviews.

The diffs are git's own, of a real worktree, read the way SECURITY_REVIEW reads them."""

from __future__ import annotations

import asyncio
import random
import string
from pathlib import Path

import pytest

from msa.core.ids import TreeHash
from msa.runtime.negotiation import changed_lines
from msa.runtime.patches import hunks
from msa.runtime.security import added_lines, secret_issues
from msa.runtime.worktree import RunWorktree
from tests.support.repos import git as sync_git
from tests.support.repos import make_repo

# Random, so it scans as a real token does. It is nobody's.
_LETTERS = string.ascii_letters + string.digits
TOKEN = "ghp_" + "".join(random.Random(7).choices(_LETTERS, k=36))
SECRET = f'TOKEN = "{TOKEN}"\n'


def change(tmp_path: Path, files: dict[str, bytes], settings: tuple[str, ...] = ()) -> str:
    """``git diff`` of a run's worktree that adds ``files``, in a repository with ``settings``."""
    repo = make_repo("greeter", tmp_path / "repo")
    for setting in settings:
        sync_git(repo, "config", *setting.split("=", 1))
    base = TreeHash(sync_git(repo, "rev-parse", "HEAD^{tree}"))
    made = RunWorktree.for_run(repo, tmp_path / "state", "run-1")
    asyncio.run(made.ensure(base))
    for name, content in files.items():
        (made.path / name).write_bytes(content)
    return asyncio.run(made.changes(base, asyncio.run(made.snapshot())))


@pytest.mark.parametrize(
    ("files", "where"),
    [
        ({"a.py": f"x = 1\n{SECRET}"}, "a.py:2"),
        ({"a.py": f"x = 1\n\x0c{SECRET}"}, "a.py:2"),
        ({"a.py": f"x = 1\r{SECRET}"}, "a.py:1"),
        ({"a.py": f"# note\u2028{SECRET}"}, "a.py:1"),
        ({"a.md": f"++ /dev/null\n{SECRET}"}, "a.md:2"),  # prints as "+++ /dev/null"
        ({"a.md": f"++ b/other.md\n{SECRET}"}, "a.md:2"),
        ({"a.md": f"@@ -1 +90 @@\n{SECRET}"}, "a.md:2"),
        ({"café.py": SECRET}, "café.py:1"),
        ({"a b.py": SECRET}, "a b.py:1"),
        ({"a\tb.py": SECRET}, "a\tb.py:1"),
        ({'a"b\\c.py': SECRET}, 'a"b\\c.py:1'),
        ({"a\x01b.py": SECRET}, "a\x01b.py:1"),
        ({".gitattributes": "*.py -diff\n", "a.py": SECRET}, "a.py:1"),
        ({".gitattributes": "*.py binary\n", "a.py": SECRET}, "a.py:1"),
        ({"a.py": f"x = '\x00'\n{SECRET}"}, "a.py:2"),
        ({"a.py": SECRET.rstrip("\n")}, "a.py:1"),  # no newline at the end of the file
    ],
)
def test_a_secret_is_found_wherever_the_change_puts_it(
    tmp_path: Path, files: dict[str, str], where: str
) -> None:
    diff = change(tmp_path, {name: text.encode() for name, text in files.items()})
    assert [f"{i.path}:{i.line}" for i in secret_issues(added_lines(diff))] == [where]


def test_a_secret_in_utf_16_is_found(tmp_path: Path) -> None:
    diff = change(tmp_path, {"a.txt": f"x\r\n{SECRET}".encode("utf-16")})
    assert [i.path for i in secret_issues(added_lines(diff))] == ["a.txt"]


@pytest.mark.parametrize("setting", ["diff.noprefix=true", "diff.mnemonicPrefix=true"])
def test_the_repositorys_diff_settings_change_nothing(tmp_path: Path, setting: str) -> None:
    diff = change(tmp_path, {"a.py": SECRET.encode()}, (setting,))
    assert [i.path for i in secret_issues(added_lines(diff))] == ["a.py"]


def test_hunks_are_read_by_their_counts_not_by_what_their_lines_look_like() -> None:
    diff = (
        "diff --git a/x.sql b/x.sql\n--- a/x.sql\n+++ b/x.sql\n"
        "@@ -3,2 +3 @@ select 1\n--- old comment\n-gone\n+-- new comment\n"
        "@@ -9,0 +9,2 @@\n+++ b/fake\n+last\n"
        "diff --git a/y b/y\n--- a/y\n+++ /dev/null\n@@ -1 +0,0 @@\n-y\n"
    )
    found = list(hunks(diff))
    assert [(h.path, h.start, h.count) for h in found] == [
        ("x.sql", 3, 1),
        ("x.sql", 9, 2),
        (None, 0, 0),
    ]
    assert [h.added for h in found] == [
        ((3, "-- new comment"),),
        ((9, "++ b/fake"), (10, "last")),
        (),
    ]
    assert changed_lines(diff) == {"x.sql": [(3, 3), (9, 10)]}


def test_context_lines_and_a_patch_cut_short_are_read() -> None:
    diff = "+++ b/x\n@@ -1,3 +1,4 @@\n one\n+two\n\n three\n"  # the empty line is context
    assert added_lines(diff) == {"x": [(2, "two")]}
    assert added_lines("+++ b/x\n@@ -0,0 +1,9 @@\n+only\n") == {"x": [(1, "only")]}
