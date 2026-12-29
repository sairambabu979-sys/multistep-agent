"""Finding secrets in text: credentials that must never be committed, journaled or sent.

The scanner is used wherever text crosses a trust boundary:

- the task, before a run is created (``msa run``) and again in VALIDATING, because the task
  is journaled and sent to the model;
- every prompt and tool result, before it is sent to the model (``mask``);
- every line a change adds, in SECURITY_REVIEW;
- the final patch, in FINAL_VERIFICATION.

The rules favour precision. Provider formats (AWS, GitHub, GitLab, npm, Anthropic, OpenAI,
Slack, Google, Stripe and private key blocks) are matched directly. Generic credential
assignments, typed declarations and database URLs count only when the value or embedded
password looks random (entropy) and is not a placeholder. A missed secret is possible; a
flood of false alarms would teach people to ignore the gate.

A match never carries the secret. ``Match.redacted`` keeps the first four characters and
the length, which is enough to find the line and too little to use the key, because
reports, journals and run files are all stored.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlsplit

_PROVIDER_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")),
    ("aws access key id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,})")),
    ("gitlab token", re.compile(r"\b(?:glpat|gldt)-[A-Za-z0-9_-]{20,}\b")),
    ("npm token", re.compile(r"\bnpm_[A-Za-z0-9_-]{36,}\b")),
    ("anthropic api key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai api key", re.compile(r"\bsk-(?!ant-)(?:proj-)?[A-Za-z0-9_-]{32,}")),
    ("slack token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("google api key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("stripe live key", re.compile(r"\b[rs]k_live_[0-9A-Za-z]{24,}")),
)

_ASSIGNMENT = re.compile(
    r"""(?ix)
    (?<![a-z0-9_.-])  # start only where a name does, so a long unbroken line stays linear
    (?P<name>[a-z0-9_.-]*(?:password|passwd|secret(?:[_-]?key)?|api[_-]?key|access[_-]?key|
    auth[_-]?token|token|(?:database|db)[_-]?(?:url|uri)|connection[_-]?(?:string|url|uri)|dsn))
    ["']?\s*(?::\s*[a-z_][a-z0-9_.*\[\], |]*?)?\s*(?::|=)\s*
    (?P<quote>["'])(?P<value>[^"'\s]{12,})(?P=quote)
    """
)
# A whole private key: to its END line, or, in a view cut short, over the lines of base64.
_KEY_BLOCK = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"
    r"(?:(?:(?!-----BEGIN )[\s\S])*?-----END (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"
    r"|(?:\n[^\n]*?[A-Za-z0-9+/=]{40,}[^\n]*)*)"
)
_PLACEHOLDERS = (
    "example",
    "changeme",
    "change-me",
    "dummy",
    "placeholder",
    "redacted",
    "your",
    "xxxx",
    "****",
    "<",
    "${",
    "{{",
    "fake",
    "test",
    "sample",
)
MIN_ENTROPY_BITS = 3.5  # per character: random keys score 4 to 6, words about 2.5 to 3.5
_CONNECTION_NAME = re.compile(
    r"(?:database|db)[_-]?(?:url|uri)|connection[_-]?(?:string|url|uri)|dsn", re.IGNORECASE
)
_CONNECTION_PASSWORD = re.compile(r"(?i)(?:password|passwd|pwd)\s*=\s*([^;&\s]+)")


@dataclass(frozen=True, slots=True)
class Match:
    rule: str
    line: int  # 1-based, in whatever text was scanned
    redacted: str

    def render(self, path: str | None = None) -> str:
        where = f"{path}:{self.line}" if path else f"line {self.line}"
        return f"{where}: {self.rule} ({self.redacted})"


def redact(secret: str) -> str:
    return f"{secret[:4]}… ({len(secret)} chars)"


def entropy(text: str) -> float:
    """Shannon entropy in bits per character."""
    if not text:
        return 0.0
    counts = Counter(text)
    return -sum(n / len(text) * math.log2(n / len(text)) for n in counts.values())


def _looks_secret(value: str) -> bool:
    lowered = value.lower()
    return not any(p in lowered for p in _PLACEHOLDERS) and entropy(value) >= MIN_ENTROPY_BITS


def _assignment_looks_secret(match: re.Match[str]) -> bool:
    value = match["value"]
    if _looks_secret(value):
        return True
    if not _CONNECTION_NAME.search(match["name"]):
        return False
    passwords = [m[1] for m in _CONNECTION_PASSWORD.finditer(value)]
    try:
        parsed = urlsplit(value)
    except ValueError:  # malformed URL; still check the explicit connection-string form above
        return any(_looks_secret(password) for password in passwords)
    if parsed.password:
        passwords.append(unquote(parsed.password))
    passwords.extend(
        unquote(password)
        for key in ("password", "passwd", "pwd")
        for password in parse_qs(parsed.query).get(key, [])
    )
    return any(_looks_secret(password) for password in passwords)


def _generic(line: str) -> Iterable[str]:
    return (m["value"] for m in _ASSIGNMENT.finditer(line) if _assignment_looks_secret(m))


def scan_line(line: str, number: int) -> list[Match]:
    found: list[Match] = []
    for rule, pattern in _PROVIDER_RULES:
        found.extend(Match(rule, number, redact(m[0])) for m in pattern.finditer(line))
    if not found:  # a provider key is also an assignment: report it once
        found.extend(Match("credential assignment", number, redact(v)) for v in _generic(line))
    return found


def scan(text: str) -> list[Match]:
    """Every secret in ``text``, by line."""
    return [m for n, line in enumerate(text.splitlines(), start=1) for m in scan_line(line, n)]


def scan_lines(lines: Iterable[tuple[int, str]]) -> list[Match]:
    """Every secret in numbered lines, such as the lines a diff adds to one file."""
    return [m for number, line in lines for m in scan_line(line, number)]


def _mask_assignment(match: re.Match[str]) -> str:
    if not _assignment_looks_secret(match):
        return match[0]
    start, end = (i - match.start() for i in match.span("value"))
    return f"{match[0][:start]}[redacted secret: credential assignment]{match[0][end:]}"


def mask(text: str) -> str:
    """``text`` with every secret the rules find replaced by a marker, keeping its line
    count, so line numbers still hold. What no rule recognises passes through."""
    text = _KEY_BLOCK.sub(
        lambda m: "[redacted secret: private key]" + "\n" * m[0].count("\n"), text
    )
    for rule, pattern in _PROVIDER_RULES:
        text = pattern.sub(f"[redacted secret: {rule}]", text)
    return _ASSIGNMENT.sub(_mask_assignment, text)
