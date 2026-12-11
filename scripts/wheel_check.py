"""Install the built wheel the way a user would, and use it outside the repository.

The README quickstart runs from a clone (``uv run``), so it cannot catch a wheel that is
missing a file the source tree has, or a command that only works from the repository
root. This builds the wheel, installs it into a fresh virtual environment, and from an
empty git repository elsewhere runs the first commands a new user would:

    msa version / msa config init / msa config check / msa simulate / msa replay

CI runs it on a fresh runner (the ``wheel`` job). Needs uv and git; no model key.

    python3 scripts/wheel_check.py
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Files the installed package reads at run time, beside its modules.
DATA = ("msa/starter.toml", "msa/py.typed")


def sh(*args: str | Path, cwd: Path) -> str:
    shown = " ".join(str(a) for a in args)
    sys.stdout.write(f"$ {shown}\n")
    sys.stdout.flush()
    done = subprocess.run(
        [str(a) for a in args],
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    if done.returncode != 0:
        raise SystemExit(f"failed ({done.returncode}): {shown}")
    return done.stdout


def main() -> int:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]
    with tempfile.TemporaryDirectory() as scratch:
        tmp = Path(scratch)
        sh("uv", "build", "--wheel", "--out-dir", tmp / "dist", cwd=ROOT)
        (wheel,) = (tmp / "dist").glob("*.whl")
        names = set(zipfile.ZipFile(wheel).namelist())
        missing = [name for name in DATA if name not in names]
        if missing:
            raise SystemExit(f"the wheel is missing {missing}")
        if any(name.startswith(("tests/", "scripts/")) for name in names):
            raise SystemExit("the wheel ships the test suite or the scripts")

        sh("uv", "venv", "--quiet", tmp / "venv", cwd=tmp)
        python = tmp / "venv" / "bin" / "python"
        sh("uv", "pip", "install", "--quiet", "--python", python, wheel, cwd=tmp)
        msa = tmp / "venv" / "bin" / "msa"

        # A user's own repository, nowhere near this one.
        repo = tmp / "their-repo"
        repo.mkdir()
        sh("git", "init", "--quiet", cwd=repo)
        sh(
            "git", "-c", "user.name=u", "-c", "user.email=u@example.invalid",
            "commit", "--quiet", "--allow-empty", "-m", "init", cwd=repo,
        )  # fmt: skip

        if sh(msa, "version", cwd=repo).strip() != version:
            raise SystemExit(f"msa version is not {version}")
        sh(msa, "config", "init", cwd=repo)
        sh(msa, "config", "check", cwd=repo)
        ran = sh(msa, "simulate", "--seed", "21", "--run-id", "demo", cwd=repo)
        if ": COMPLETED: completed (aegis/" not in ran.splitlines()[-1]:
            raise SystemExit("the simulated run did not complete")
        sh(msa, "replay", "demo", cwd=repo)
    sys.stdout.write("ok: the wheel installs and runs outside the repository\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
