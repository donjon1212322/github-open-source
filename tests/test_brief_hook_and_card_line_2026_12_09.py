"""The brief's opening line and the card line: the model writes them.

09.12, owner question: "может заголовок тоже пусть пишет гемини?" The model
already does - but the anchor filter only counted DIGITS and names from the
``models`` array, so "Five model releases and one math verification framework
hit developer feeds this week..." was thrown away (number as a word, no model
name in the first clause) and the post opened with a dry story bullet instead.
These tests pin the wider anchor rule and keep the counter-telemetry ban.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from ghos_v6.news import (  # noqa: E402
    _looks_like_service_copy,
    _narrative_hook,
    card_hook_text,
    _safe_hook,
)

MODEL_HOOK_08_12 = (
    "Five model releases and one math verification framework hit developer "
    "feeds this week, and the thing I can't stop thinking about is how quickly "
    "small vision models became good enough to run on a laptop."
)
COUNTER_HOOK = (
    "7 exact names, 3 official launches, 0 only announced, 1 unverified claim. "
    "gemini-nano-banana-3 leads the watch - what would you actually re-run first?"
)


def _brief(hook: str, *, title: str = "Nano Banana 3", models: list[str] | None = None):
    return {
        "headline": "New image models are reshaping developer workflows",
        "hook": COUNTER_HOOK,
        "narrative_hook": hook,
        "summary": "An overview of recent releases.",
        "why_devs": "It changes how you run local inference.",
        "models": models if models is not None else ["Nano Banana 3"],
        "stories": [
            {
                "title": title,
                "bullets": [
                    "Google released Nano Banana 3 with support for transparent PNGs."
                ],
                "why": "Local vision becomes practical.",
                "status": "official_release",
                "basis": "official model card",
                "models": models if models is not None else ["Nano Banana 3"],
            }
        ],
    }


def test_a_number_written_as_a_word_still_keeps_the_model_hook():
    brief = _brief(MODEL_HOOK_08_12, models=[])
    assert _safe_hook(brief) == MODEL_HOOK_08_12, \
        "the story bullet must not replace the model's opening line"


def test_a_name_from_a_story_title_counts_as_an_anchor():
    brief = _brief("The tiny speech engine that fits on a floppy is the one I keep testing",
                   title="Wilga Speech Model", models=[])
    assert _safe_hook(brief).startswith("The tiny speech engine")


def test_counter_telemetry_is_still_rejected():
    brief = _brief("")
    assert _looks_like_service_copy(COUNTER_HOOK)
    assert _safe_hook(brief) == _narrative_hook(brief)
    assert "exact names" not in _safe_hook(brief)


def test_a_hook_without_any_concrete_thing_is_replaced():
    brief = _brief("This digest covers recent AI releases and updates from many channels.")
    assert _safe_hook(brief) == _narrative_hook(brief)


def test_the_card_prefers_the_line_the_model_wrote_for_it():
    brief = _brief(MODEL_HOOK_08_12)
    brief["card_hook_raw"] = "Vision models that finally fit on a laptop"
    brief["card_hook"] = card_hook_text(brief)
    assert card_hook_text(brief) == "Vision models that finally fit on a laptop"


def test_the_card_keeps_a_concrete_fact_when_the_model_wrote_no_card_line():
    """A post teaser ("Five model releases...") is a weak card line.

    The card sits right under that same sentence in the post, so it must not
    repeat it; it carries the concrete fact instead, until the model supplies
    its own dedicated ``card_hook``.
    """
    brief = _brief(MODEL_HOOK_08_12)
    text = card_hook_text(brief)
    assert text.startswith("Google released Nano Banana 3"), text
    assert not text.startswith("Five model releases")
    assert len(text) <= 110 and not text.endswith("...")


def test_the_card_line_is_stored_for_review_after_publication():
    source = (REPO / "src" / "ghos_v6" / "pipeline.py").read_text(encoding="utf-8")
    assert '"card_hook_raw": brief.get("card_hook_raw") or "",' in source, \
        "without it the model's card line cannot be reviewed after the fact"
    assert '"narrative_hook": brief.get("narrative_hook") or "",' in source
