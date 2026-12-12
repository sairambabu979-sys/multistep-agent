"""Draw docs/demo/run.svg: the definition-of-done run (docs/demo/timeline.txt), animated.

The README's demo. Each journaled event appears in turn, and the four events where a stage
caught one of the scripted Coder's planted mistakes carry a note saying which. The run was
made with the model scripted (docs/demo/README.md says so, and so does the picture); every
other stage ran for real. It needs nothing but this repository, so `make docs` keeps it in
step with the snapshot, and a unit test fails if it is not.

    python3 scripts/demo_svg.py
"""

from __future__ import annotations

import re
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TIMELINE = ROOT / "docs" / "demo" / "timeline.txt"
OUT = ROOT / "docs" / "demo" / "run.svg"

TITLE = "msa run: Add Store.restock(sku, quantity) and receive(store, note)"
SUBTITLE = "the definition-of-done run, model scripted, every gate real (docs/demo)"
# The four planted mistakes, by the event that caught each (docs/demo/README.md's table).
CAUGHT = {
    "StaticAnalysisFailed": "print() in library code: a hard repository preference (ruff T201)",
    "UnitTestsFailed": "restock() accepts 0: the blind Tester's acceptance test fails",
    "SecurityReviewFailed": "eval() parses a quantity: found in the syntax tree, not negotiable",
    "NegotiationRoundCompleted": (
        "receive() is not atomic: the Reviewer's finding, the Coder accepts"
    ),
}
END = "approved by a person, committed as aegis/run-1 with Approved-by:"

CHAR_W, LINE_H, PAD, TOP = 7.8, 19, 18, 62
STEP, HOLD, FADE = 0.32, 4.0, 0.8  # seconds per line, at the end, and to clear
_ROW = re.compile(r"\s*(\d+)\s+(\S+) -> (\S+)\s+(\S+)\s+\[(.*)\]")


def rows(timeline: str) -> list[tuple[str, str]]:
    """(text, kind) for each line to draw: an event, a catch's note, or the ending."""
    out: list[tuple[str, str]] = []
    for line in timeline.splitlines():
        match = _ROW.fullmatch(line)
        if match is None:
            continue
        seq, source, target, event, _ = match.groups()
        caught = event in CAUGHT
        out.append((f"{seq:>3}  {source} -> {target}  {event}", "fail" if caught else "event"))
        if caught:
            out.append((f"       caught: {CAUGHT[event]}", "note"))
    out.append((f"     {END}", "done"))
    return out


def svg(timeline: str) -> str:
    """The animated picture, looping: lines appear one by one, hold, and clear."""
    lines = rows(timeline)
    width = int(PAD * 2 + CHAR_W * max(len(TITLE), *(len(text) for text, _ in lines)))
    height = TOP + LINE_H * len(lines) + PAD
    total = STEP * len(lines) + HOLD + FADE
    styles = [
        "text{font:13px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;"
        "white-space:pre;opacity:0}",
        ".h{opacity:1;fill:#e6edf3;font-weight:600}.s{opacity:1;fill:#8b949e}",
        ".event{fill:#c9d1d9}.fail{fill:#ff7b72}.note{fill:#e3b341}.done{fill:#3fb950}",
    ]
    body = []
    for i, (text, kind) in enumerate(lines):
        start = 100 * STEP * i / total
        shown = 100 * (STEP * i + 0.15) / total
        gone = 100 * (total - FADE) / total
        styles.append(
            f"@keyframes k{i}{{0%,{start:.2f}%{{opacity:0}}{shown:.2f}%,{gone:.2f}%"
            f"{{opacity:1}}100%{{opacity:0}}}}"
            f".l{i}{{animation:k{i} {total:.1f}s linear infinite}}"
        )
        y = TOP + LINE_H * (i + 1) - 5
        body.append(f'<text class="{kind} l{i}" x="{PAD}" y="{y}">{escape(text)}</text>')
    return "\n".join(
        [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" role="img" aria-label="{escape(TITLE)}">',
            f"<style>{''.join(styles)}</style>",
            f'<rect width="{width}" height="{height}" rx="8" fill="#0d1117"/>',
            f'<text class="h" x="{PAD}" y="28">{escape(TITLE)}</text>',
            f'<text class="s" x="{PAD}" y="48">{escape(SUBTITLE)}</text>',
            *body,
            "</svg>",
            "",
        ]
    )


def main() -> int:
    OUT.write_text(svg(TIMELINE.read_text(encoding="utf-8")), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
