"""scripts/demo_svg.py: the README's animated demo is the definition-of-done run's timeline."""

from __future__ import annotations

from scripts.demo_svg import CAUGHT, OUT, TIMELINE, rows, svg


def test_the_picture_is_up_to_date() -> None:
    """`make docs` regenerates it; a new demo snapshot without it fails here."""
    assert OUT.read_text(encoding="utf-8") == svg(TIMELINE.read_text(encoding="utf-8"))


def test_every_planted_mistake_is_shown_where_it_was_caught() -> None:
    drawn = rows(TIMELINE.read_text(encoding="utf-8"))
    for event, note in CAUGHT.items():
        at = next(i for i, (text, _) in enumerate(drawn) if text.endswith(f"  {event}"))
        assert drawn[at] == (drawn[at][0], "fail")
        assert drawn[at + 1] == (f"       caught: {note}", "note")
    assert drawn[-1][1] == "done"
    assert sum(kind in {"event", "fail"} for _, kind in drawn) == len(
        TIMELINE.read_text(encoding="utf-8").splitlines()
    )


def test_it_says_the_model_was_scripted() -> None:
    assert "model scripted" in OUT.read_text(encoding="utf-8")
