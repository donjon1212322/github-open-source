"""Defects the first brief with the new prompts exposed on 08.12."""
from __future__ import annotations

import json
from pathlib import Path

from ghos_v6.news import (
    _hedge,
    _narrative_hook,
    brief_covered_names,
    replace_models_line,
)

FIXTURE = Path(__file__).parent / "fixtures" / "brief_2026_12_07.json"


def _brief() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_a_model_no_story_covers_is_not_printed_on_the_card():
    """Qwen4-35B-A3B was the biggest thing on the card and inside nothing."""
    names = brief_covered_names(_brief())
    assert "Qwen4-35B-A3B" not in names, names
    assert names[0] == "DeepSeek V4 Flash", names


def test_a_model_named_only_by_a_shorter_token_still_counts():
    """The story says "RuModernBert encoders"; the list says RuModernBertSmall."""
    assert "RuModernBertSmall" in brief_covered_names(_brief())


def test_the_hook_is_never_cut_mid_thought():
    """The published hook ended "…allows running 180B" with no full stop."""
    hook = _narrative_hook(_brief())
    assert hook.endswith("."), hook
    assert "180B" in hook and "parameter models" in hook
    assert not hook.endswith("180B")


def test_the_hook_does_not_name_the_same_model_twice():
    hook = _narrative_hook(_brief())
    assert hook.count("Magnitude") == 1, hook


def test_a_release_verb_agrees_with_its_subject():
    """Gemini wrote "They introduced FreeHand"; the channel printed "They shown"."""
    assert _hedge("They introduced FreeHand.") == "They showed FreeHand."
    assert _hedge("It was introduced in March.") == "It was shown in March."


def test_the_models_line_follows_the_models_that_are_actually_inside():
    text = "head\n🧬 <b>In this brief:</b> Qwen4-35B-A3B · mmBERT\n\ntail"
    fixed = replace_models_line(text, "DeepSeek V4 Flash · mmBERT")
    assert "Qwen4" not in fixed
    assert "In this brief:</b> DeepSeek V4 Flash · mmBERT" in fixed
    assert fixed.endswith("tail")
