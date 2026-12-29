"""SECURITY_REVIEW (ADR-015): what the change adds, held to rules no one can negotiate.

``run_security_review(tree)`` looks only at what the run changed from the base tree, so a
repository's existing debt never blocks a run, and nothing the run adds escapes:

1. **Secrets** in any added line, in any file, the Tester's included (``msa.secrets``).
   Always blocking.
2. **Insecure code** in the added lines of Python files, found in the syntax tree, never by
   matching text: ``eval``/``exec``, shell commands (``shell=True``, ``os.system``,
   ``os.popen``, ``asyncio.create_subprocess_shell``), unpickling, unsafe YAML loaders,
   TLS verification turned off. These block. Weak hashes without
   ``usedforsecurity=False``, ``tempfile.mktemp``, world-writable modes and ``debug=True``
   are reported but do not block.
3. **Dependencies.** A changed manifest (``pyproject.toml``, ``requirements*.txt``, lock
   files, ``package.json``...) is always listed, so the person approving sees it. With
   ``[security].forbid_new_dependencies`` it blocks. The pinned Python dependencies the
   change adds (``msa.runtime.dependencies``) are audited with pip-audit
   (``[security].audit_command``, on by default): a known vulnerability in one blocks. An
   audit that cannot run (pip-audit missing, no network, a timeout) is reported, and does
   not block: it says nothing about the change. ``audit_command = []`` turns it off.

A blocking finding never reaches negotiation: the core sends it straight to rework. It goes
to whoever can fix all of them: the Tester when every one is in its files, which the Coder
may not edit; otherwise the Coder (the Tester's come back on the next pass, since every
gate re-runs after a revision).
"""

from __future__ import annotations

import ast
import importlib.util
import os
import shutil
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from fnmatch import fnmatchcase
from pathlib import PurePosixPath
from typing import Literal

from msa.config import Role
from msa.core.effects import Effect, RunSecurityReview
from msa.core.events import AnyEvent, SecurityReviewFailed, SecurityReviewPassed
from msa.core.ids import TreeHash
from msa.core.values import Owner
from msa.lines import split_lines
from msa.runtime import dependencies
from msa.runtime.context import RunContext
from msa.runtime.patches import hunks
from msa.runtime.verify import removed_section
from msa.secrets import scan_lines
from msa.tools.errors import CommandUnavailable

type Severity = Literal["critical", "high", "medium"]
BLOCKING: frozenset[str] = frozenset({"critical", "high"})
RECORDS = "security.jsonl"
MANIFESTS = (
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements*.txt",
    "requirements*.in",
    "uv.lock",
    "poetry.lock",
    "Pipfile",
    "Pipfile.lock",
    "package.json",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "Cargo.toml",
    "Cargo.lock",
    "go.mod",
    "go.sum",
)


@dataclass(frozen=True, slots=True)
class Issue:
    path: str
    line: int
    severity: Severity
    rule: str
    detail: str

    @property
    def blocking(self) -> bool:
        return self.severity in BLOCKING

    def render(self) -> str:
        return f"- **{self.severity}** `{self.path}:{self.line}` {self.rule}: {self.detail}"


# ---------- what the change adds


def added_lines(diff: str) -> dict[str, list[tuple[int, str]]]:
    """The lines a ``git diff`` adds, with their new-side numbers, per file."""
    added: dict[str, list[tuple[int, str]]] = {}
    for hunk in hunks(diff):
        if hunk.path is not None and hunk.added:
            added.setdefault(hunk.path, []).extend(hunk.added)
    return added


def secret_issues(added: Mapping[str, Sequence[tuple[int, str]]]) -> list[Issue]:
    return [
        Issue(path, m.line, "critical", "secret", f"{m.rule} ({m.redacted}); never commit one")
        for path, lines in sorted(added.items())
        for m in scan_lines(lines)
    ]


# ---------- insecure code, by the syntax tree


def _imports(tree: ast.Module) -> dict[str, str]:
    """Local name -> the dotted name it stands for, from the module's imports."""
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names[alias.asname or alias.name.split(".")[0]] = (
                    alias.name if alias.asname else alias.name.split(".")[0]
                )
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for alias in node.names:
                names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return names


def _dotted(node: ast.expr, imports: Mapping[str, str]) -> str | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    head = imports.get(node.id, node.id)
    return ".".join([head, *reversed(parts)])


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _is_const(node: ast.expr | None, value: object) -> bool:
    return isinstance(node, ast.Constant) and node.value is value


_SHELL = {
    "asyncio.create_subprocess_shell",
    "os.system",
    "os.popen",
    "commands.getoutput",
    "subprocess.getoutput",
    "subprocess.getstatusoutput",
}
_SUBPROCESS = {
    "subprocess.run",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
    "subprocess.Popen",
}
_UNSAFE_DESERIALIZATION = {
    "pickle.load",
    "pickle.loads",
    "cPickle.load",
    "cPickle.loads",
    "dill.loads",
    "yaml.unsafe_load",
    "yaml.unsafe_load_all",
}
_SAFE_YAML = {"SafeLoader", "CSafeLoader", "BaseLoader"}
_WEAK_HASH = {"hashlib.md5", "hashlib.sha1"}
_HTTP = ("requests.", "httpx.")
# Arguments that alone make a call insecure: adding one to an existing call is the change.
_RISKY: Mapping[str, object] = {"shell": True, "verify": False, "debug": True}
_NONE = object()  # no constant is this


def _call_issues(call: ast.Call, name: str) -> Iterable[tuple[Severity, str, str]]:  # noqa: PLR0912 (one case per rule)
    if name in {"eval", "exec"}:
        yield "high", "code execution", f"`{name}()` runs arbitrary code"
    elif name in _SHELL:
        yield "high", "shell command", f"`{name}()` runs its argument through a shell"
    elif name in _SUBPROCESS and _is_const(_keyword(call, "shell"), True):
        yield "high", "shell command", f"`{name}(shell=True)`: pass an argv list instead"
    elif name in _UNSAFE_DESERIALIZATION:
        yield "high", "unsafe deserialization", f"`{name}()` can run code from its input"
    elif name == "yaml.load":
        loader = _keyword(call, "Loader") or (call.args[1] if len(call.args) > 1 else None)
        loaded = loader.attr if isinstance(loader, ast.Attribute) else None
        if loaded is None and isinstance(loader, ast.Name):
            loaded = loader.id
        if loaded not in _SAFE_YAML:
            yield "high", "unsafe deserialization", "`yaml.load()` without a safe Loader"
    elif name == "ssl._create_unverified_context":
        yield "high", "TLS verification off", f"`{name}()` accepts any certificate"
    elif name.startswith(_HTTP) and _is_const(_keyword(call, "verify"), False):
        yield "high", "TLS verification off", f"`{name}(verify=False)` accepts any certificate"
    elif name in _WEAK_HASH and not _is_const(_keyword(call, "usedforsecurity"), False):
        yield (
            "medium",
            "weak hash",
            f"`{name}()`: use sha256, or say `usedforsecurity=False` for a checksum",
        )
    elif name == "tempfile.mktemp":
        yield (
            "medium",
            "temp file race",
            "`tempfile.mktemp()`: use `mkstemp` or `NamedTemporaryFile`",
        )
    elif name in {"os.chmod", "os.fchmod"} and len(call.args) > 1:
        mode = call.args[1]
        if isinstance(mode, ast.Constant) and isinstance(mode.value, int) and mode.value & 0o002:
            yield "medium", "world-writable", f"`{name}(..., {oct(mode.value)})`"
    if name.endswith(".run") and _is_const(_keyword(call, "debug"), True):
        yield "medium", "debug mode", f"`{name}(debug=True)` must not ship"


def _git_lines(source: str) -> list[int]:
    """The git line each of Python's lines is on: Python also ends a line at a lone
    carriage return, git does not."""
    return [
        number
        for number, line in enumerate(split_lines(source), start=1)
        for _ in range(1 + line.count("\r"))
    ]


def _call_lines(call: ast.Call) -> list[int]:
    """The lines that make ``call`` what it is: the function's name, and a risky argument."""
    named = range(call.lineno, (call.func.end_lineno or call.lineno) + 1)
    risky = (
        k.lineno for k in call.keywords if k.arg and _is_const(k.value, _RISKY.get(k.arg, _NONE))
    )
    return [*named, *risky]


def code_issues(path: str, source: str, lines: Iterable[int]) -> list[Issue]:
    """Insecure calls on the given (added) lines of one Python file."""
    wanted = set(lines)
    source = source.removeprefix("\ufeff")  # a byte-order mark: valid in a file, not in a str
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError:
        return []  # STATIC_ANALYSIS reports syntax; nothing here to judge
    imports = _imports(tree)
    on = _git_lines(source)
    issues = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        line = next((on[n - 1] for n in _call_lines(node) if on[n - 1] in wanted), None)
        if line is None:
            continue
        name = _dotted(node.func, imports)
        if name is None:
            continue
        for severity, rule, detail in _call_issues(node, name):
            issues.append(Issue(path, line, severity, rule, detail))
    return issues


def is_manifest(path: str) -> bool:
    return any(fnmatchcase(PurePosixPath(path).name, pattern) for pattern in MANIFESTS)


def owner_of(issues: Sequence[Issue], tester: Sequence[str]) -> Owner:
    def testers(path: str) -> bool:
        return any(path == d or path.startswith(f"{d}/") for d in tester)

    blocking = [i for i in issues if i.blocking]
    return Owner.TESTER if blocking and all(testers(i.path) for i in blocking) else Owner.CODER


# ---------- the executor


def audit_argv(command: Sequence[str], path: str) -> list[str]:
    """``[security].audit_command`` as it runs. pip-audit is one of msa's own dependencies,
    but an install that puts only ``msa`` on PATH (``uv tool install``, ``pipx``) leaves its
    ``pip-audit`` command unreachable. Then the one installed with msa runs, by msa's own
    interpreter, so the audit that is on by default works wherever msa does (ADR-020)."""
    if (
        tuple(command[:1]) == ("pip-audit",)
        and shutil.which("pip-audit", path=path) is None
        and importlib.util.find_spec("pip_audit") is not None
    ):
        return [sys.executable, "-m", "pip_audit", *command[1:]]
    return list(command)


class SecurityExecutor:
    def __init__(self, context: RunContext) -> None:
        self.context = context

    async def execute(self, effect: Effect, *, now: datetime) -> AnyEvent:
        command = effect.command
        if not isinstance(command, RunSecurityReview):
            raise TypeError(f"the security review cannot execute {command.kind}")
        ctx = self.context
        removed = await ctx.worktree.prune()
        current = await ctx.worktree.snapshot()
        if current != command.tree:
            raise RuntimeError(
                f"the worktree holds tree {current}, but the security review was asked for "
                f"{command.tree}"
            )
        tree = command.tree
        base = await ctx.worktree.base_tree()
        added = added_lines(await ctx.worktree.changes(base, tree))
        issues = secret_issues(added)
        for path, lines in sorted(added.items()):
            if path.endswith(".py"):
                source = await ctx.worktree.read(tree, path) or ""
                issues += code_issues(path, source, (n for n, _ in lines))
        changed = await ctx.worktree.changed_files(base, tree, deleted=True)
        manifests = [p for p in changed if is_manifest(p)]
        sections, dependency_issues = await self._dependencies(manifests, base, tree, effect.id)
        issues += dependency_issues

        blocking = [i for i in issues if i.blocking]
        verdict = "FAILED" if blocking else "passed"
        out = [f"# Security review of tree {tree}: {verdict}", ""]
        scope = sum(len(v) for v in added.values())
        out += [f"{scope} added line(s) in {len(added)} file(s) checked.", ""]
        if issues:
            out += ["## Findings", "", *(i.render() for i in issues), ""]
        else:
            out += ["No secrets and no insecure calls in the added lines.", ""]
        out += sections
        if removed:
            out.append(removed_section(removed))
        report = "\n".join(out)
        digest = ctx.files.put(report)
        tester = ctx.config.capabilities.owned_directories(Role.TESTER)
        owner = owner_of(issues, tester)
        ctx.files.record(
            RECORDS,
            {
                "effect": effect.id,
                "tree": tree,
                "verdict": "failed" if blocking else "passed",
                "blocking": len(blocking),
                "advisory": len(issues) - len(blocking),
                "manifests": manifests,
                "owner": owner.value if blocking else None,
                "report": digest,
            },
        )
        if blocking:
            return SecurityReviewFailed(
                at=now, effect_id=effect.id, tree=tree, report=digest, owner=owner
            )
        return SecurityReviewPassed(at=now, effect_id=effect.id, tree=tree, report=digest)

    async def _dependencies(
        self, manifests: Sequence[str], base: TreeHash, tree: TreeHash, effect_id: str
    ) -> tuple[list[str], list[Issue]]:
        if not manifests:
            return [], []
        policy = self.context.config.security
        listed = "\n".join(f"- `{p}`" for p in manifests)
        sections = [
            "## Dependency manifests changed\n\nA person approving this change should see "
            f"these:\n\n{listed}\n"
        ]
        issues = []
        if policy.forbid_new_dependencies:
            issues += [
                Issue(p, 1, "high", "dependency change", "forbidden by [security]")
                for p in manifests
            ]
        if not policy.audit_command:
            sections.append("No dependency audit is configured ([security].audit_command = []).\n")
            return sections, issues
        audit, audit_issues = await self._audit(manifests, base, tree, effect_id)
        return [*sections, audit], issues + audit_issues

    async def _audit(
        self, manifests: Sequence[str], base: TreeHash, tree: TreeHash, effect_id: str
    ) -> tuple[str, list[Issue]]:
        """pip-audit on the pinned Python dependencies the change adds: the section of the
        report, and the findings. A vulnerability is high; an audit that did not run is
        medium, so it is seen and does not block."""
        ctx = self.context
        pins: list[dependencies.Pin] = []
        unpinned: list[str] = []
        unread: list[Issue] = []
        other = [p for p in manifests if dependencies.kind_of(p) is None]
        for path in manifests:
            if dependencies.kind_of(path) is None:
                continue
            head = await ctx.worktree.read(tree, path) or ""
            before = await ctx.worktree.read(base, path) or ""
            try:
                added = dependencies.additions(path, head, before)
            except ValueError as exc:
                unread.append(Issue(path, 1, "medium", "dependency audit did not run", str(exc)))
                continue
            pins += added.pins
            unpinned += added.unpinned
        lines = ["## Dependency audit", ""]
        if other:
            lines.append(
                "Not audited (pip-audit covers Python dependencies only): "
                + ", ".join(f"`{p}`" for p in other)
                + "."
            )
        if unpinned:
            lines += ["Added without an exact version, so not audited:", ""]
            lines += [f"- `{spec}`" for spec in unpinned]
            lines.append("")
        if not pins:
            lines.append("No pinned Python dependency was added: there is nothing to audit.")
            return "\n".join(lines) + "\n", unread
        lines += [f"Audited: {', '.join(f'`{p.name}=={p.version}`' for p in pins)}.", ""]
        found, failure = await self._pip_audit(pins, effect_id)
        if failure is not None:
            lines.append(f"The audit did not run: {failure}")
            path = pins[0].path
            return "\n".join(lines) + "\n", [
                *unread,
                Issue(path, 1, "medium", "dependency audit did not run", failure),
            ]
        where = {(p.name, p.version): p.path for p in pins}
        issues = [
            Issue(
                where.get((v.name, v.version), pins[0].path),
                1,
                "high",
                "vulnerable dependency",
                f"{v.name} {v.version}: {', '.join(v.ids)}"
                + (f"; fixed in {', '.join(v.fixed_in)}" if v.fixed_in else "; no fixed version"),
            )
            for v in found
        ]
        lines.append(
            f"{len(found)} of {len(where)} added dependencies have known vulnerabilities."
            if found
            else "No known vulnerability in the added dependencies."
        )
        return "\n".join(lines) + "\n", unread + issues

    async def _pip_audit(
        self, pins: Sequence[dependencies.Pin], effect_id: str
    ) -> tuple[list[dependencies.Vulnerable], str | None]:
        """pip-audit's findings on ``pins``, or why it did not run."""
        ctx = self.context
        policy = ctx.config.security
        requirements = (
            ctx.files.directory.resolve() / "audit" / f"{effect_id.replace(':', '-')}.txt"
        )
        requirements.parent.mkdir(parents=True, exist_ok=True)
        requirements.write_text(dependencies.requirements(pins), encoding="utf-8")
        argv = audit_argv(policy.audit_command, os.environ.get("PATH", ""))
        argv += ["--no-deps", "--disable-pip", "--progress-spinner", "off"]
        argv += ["--format", "json", "--requirement", str(requirements)]
        sandbox = ctx.sandbox(Role.CODER)
        try:
            done = await sandbox.execute(
                argv,
                shown=" ".join(policy.audit_command),
                merge=False,
                network=True,
                timeout=policy.audit_timeout_seconds,
            )
        except CommandUnavailable as exc:
            return [], str(exc)
        if done.timed_out:
            return (
                [],
                f"{policy.audit_command[0]} timed out after {policy.audit_timeout_seconds:g}s",
            )
        try:
            return dependencies.vulnerable(done.stdout), None
        except ValueError:
            output = done.stderr.strip() or done.stdout.strip()
            said = (output.splitlines() or ["no output"])[-1]
            return [], f"{policy.audit_command[0]} exited {done.exit_code}: {said}"
