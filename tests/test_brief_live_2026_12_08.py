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


def test_a_long_fact_takes_the_footer_instead_of_vanishing(tmp_path):
    """The first fact missed the narrow column by 15 px, so the footer fell back
    to a story counter and the measured numbers disappeared silently."""
    from PIL import Image, ImageChops

    from ghos_v6.cards import render_ai_brief_card_v5

    def footer(facts: str, name: str):
        out = render_ai_brief_card_v5(
            "", "A new open-source Rust inference engine named Magnitude allows running 180B parameter models",
            "Magnitude", tmp_path / name, stories=5,
            subhead="DeepSeek V4 Flash · MiniMax-M4",
            facts_line=facts, date_label="07 DEC 2026",
        )
        return Image.open(out).convert("RGB").crop((0, 540, 1200, 600))

    counter = footer("", "counter.png")
    long_fact = footer(
        "Magnitude allows running 180B parameter models  ·  speeds up to 56 tokens per second",
        "fact.png",
    )
    diff = ImageChops.difference(counter, long_fact).getbbox()
    assert diff is not None, "the long fact rendered exactly like the counter"
    assert diff[2] > 400, diff


def test_the_big_name_belongs_to_the_story_the_benefit_talks_about():
    """Qwen4-35B-A3B was 96 px tall while the benefit line described an engine."""
    from ghos_v6.news import card_hook_text, card_identifier

    brief = _brief()
    benefit = card_hook_text(brief)
    name = card_identifier(brief, benefit)
    assert name == "Magnitude", name
    assert name != "DeepSeek V4 Flash"


def test_a_model_named_in_the_benefit_wins_over_the_story_title():
    """Coherence by construction: the 96 px name must be in the line below it."""
    from ghos_v6.news import card_identifier

    brief = {
        "models": ["DeepSeek V4 Flash"],
        "stories": [{"title": "SGLang 1.0 Paged Experts",
                     "bullets": ["SGLang 1.0 lets DeepSeek V4 Flash run on 16GB of VRAM."]}],
    }
    assert card_identifier(brief, "DeepSeek V4 Flash runs on 16GB of VRAM") == "DeepSeek V4 Flash"


def test_a_fact_already_in_the_benefit_line_is_not_repeated_in_the_footer(tmp_path):
    """The repainted 3697 card printed one sentence in both places."""
    from PIL import Image, ImageChops

    from ghos_v6.cards import render_ai_brief_card_v5

    benefit = "A new open-source Rust inference engine named Magnitude allows running 180B parameter models"

    def footer(facts: str, name: str):
        out = render_ai_brief_card_v5(
            "", benefit, "Magnitude", tmp_path / name, stories=5,
            subhead="DeepSeek V4 Flash", facts_line=facts, date_label="08 DEC 2026",
        )
        return Image.open(out).convert("RGB").crop((0, 540, 1200, 600))

    repeated_only = footer(benefit[:60], "a.png")
    with_second = footer(f"{benefit[:60]}  ·  speeds up to 56 tokens per second", "b.png")
    assert ImageChops.difference(repeated_only, with_second).getbbox() is not None, \
        "the repeated fact survived and pushed the real one out"


def test_a_participle_after_a_personal_subject_is_repaired():
    """Story 5 of brief 3697 reads "They shown FreeHand" in the live post."""
    from ghos_v6.news import fix_subject_verb_agreement

    assert fix_subject_verb_agreement("They shown FreeHand, a minimal framework.") == \
        "They showed FreeHand, a minimal framework."
    assert fix_subject_verb_agreement("It was shown to work.") == "It was shown to work."
    assert fix_subject_verb_agreement("The paper shown here is old.") == "The paper shown here is old."


def test_the_post_does_not_claim_no_ads_no_hype():
    """Owner 08.12: "зачем эта информация про no ads, no hype"."""
    from ghos_v6.news import format_ai_brief_digest, replace_masthead

    rendered = format_ai_brief_digest(_brief())
    assert "no ads" not in rendered.lower()
    assert rendered.startswith("🛰️ <b>AI Brief</b>")

    published = "🛰️ <b>AI Brief</b> · <i>no ads, no hype</i>\n\n<b>Hook</b>\n\ntail"
    assert replace_masthead(published) == "🛰️ <b>AI Brief</b>\n\n<b>Hook</b>\n\ntail"


def test_the_dev_to_title_leads_with_names_the_reader_can_find():
    """The live dev.to title led with Qwen4-35B-A3B, covered by no story."""
    from ghos_v6.content_adapters import news_article_title
    from ghos_v6.news import brief_exact_names

    brief = _brief()
    assert brief_exact_names(brief) == ["DeepSeek V4 Flash", "mmBERT"]
    title = news_article_title(
        "Running Massive MoE Models Locally Without Breaking the Bank", brief
    )
    assert title.startswith("DeepSeek V4 Flash + mmBERT:"), title
    assert "Qwen4" not in title


def test_the_cover_does_not_list_a_story_under_a_name_it_already_printed():
    """The cover said "DeepSeek V4 Flash" and then repeated it in the middle."""
    from ghos_v6.news_cover import also_inside

    topic = {
        "brief": {
            "models": ["DeepSeek V4 Flash"],
            "stories": [
                {"title": "DeepSeek V4 Flash on 16GB"},
                {"title": "Magnitude NVMe inference engine"},
                {"title": "MTS AI encoders"},
            ],
        }
    }
    line = also_inside(topic)
    assert "DeepSeek" not in line, line
    assert "Magnitude NVMe inference engine" in line
