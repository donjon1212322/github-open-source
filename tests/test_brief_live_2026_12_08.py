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


def test_a_long_fact_takes_the_footer_instead_of_vanishing(tmp_path, monkeypatch):
    """The first fact missed the narrow column by 15 px, so the footer fell back
    to a story counter and the measured numbers disappeared silently."""
    from PIL import Image, ImageChops

    from ghos_v6 import cards

    # The real font decided this test: here the fact missed the narrow column
    # by 15 px, on the CI runner it fit, and the mutation walked through. The
    # rule under test is the fallback, not the metrics, so fitting is pinned:
    # the narrow column refuses, the wide one accepts.
    def fit_only_wide(draw, value, font, width):
        return value if width >= 900 else ""

    monkeypatch.setattr(cards, "_items_that_fit", fit_only_wide)

    def footer(facts: str, name: str):
        out = cards.render_ai_brief_card_v5(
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


def test_the_meta_description_does_not_open_with_the_tldr_label():
    """dev.to builds the snippet from paragraph one — which began "> **TL;DR**"."""
    from ghos_v6.content_adapters import news_article_description

    body = "> **TL;DR** Local inference engines are finally bridging the gap between models and hardware.\n\n## Body\n"
    description = news_article_description(body)
    assert description.startswith("Local inference engines"), description
    assert "TL;DR" not in description
    assert len(description) <= 155


def test_an_adverb_said_twice_in_one_sentence_is_said_once():
    """Live article: "dynamically swapping … dynamically"."""
    from ghos_v6.content_adapters import fix_repeated_adverb

    text = "The change involves dynamically swapping weights from system memory dynamically rather than holding them."
    assert fix_repeated_adverb(text) == (
        "The change involves dynamically swapping weights from system memory rather than holding them."
    )
    # Code blocks are left alone: a duplicated word there may be the point.
    code = "```\nrun run\n```"
    assert fix_repeated_adverb(code) == code


def test_deliberate_emphasis_is_not_touched_by_the_adverb_fix():
    """Owner's rule: fix a slip, never rewrite what the writer meant.

    "very slowly, very slowly" is emphasis; dropping the second copy would
    leave "very slowly, very" - a worse sentence than the repetition.
    """
    from ghos_v6.content_adapters import fix_repeated_adverb

    emphatic = "The cache drains very slowly, very slowly, and then all at once."
    assert fix_repeated_adverb(emphatic) == emphatic
    # A sentence without the slip stays byte-identical.
    clean = "Weights move quickly between tiers, and the scheduler adapts likewise."
    assert fix_repeated_adverb(clean) == clean


def test_the_description_skips_short_lines_and_headings():
    """A two-word standfirst must not become the snippet."""
    from ghos_v6.content_adapters import news_article_description

    body = "# Title\n\nShort.\n\n---\n\nThe real sentence explains what changed and why a reader should care.\n"
    description = news_article_description(body)
    assert description.startswith("The real sentence"), description


def test_publish_markdown_sends_the_hand_written_description(monkeypatch):
    """The snippet is ours, not the first paragraph dev.to scrapes."""
    from ghos_v6 import platforms

    sent: dict[str, object] = {}

    class _Response:
        status_code = 201

        def json(self):
            return {"id": 1, "url": "https://dev.to/x"}

    monkeypatch.setattr(
        platforms.DevToClient, "_request",
        lambda self, method, url, **kw: (sent.update(kw), _Response())[1],
    )
    client = platforms.DevToClient("key")
    client.publish_markdown(
        "Title", "Body", tags=("ai",), cover_url="https://x/y.png", description="  Our own sentence.  "
    )
    article = sent["json"]["article"]  # type: ignore[index]
    assert article["description"] == "Our own sentence."
    assert article["main_image"] == "https://x/y.png"

    sent.clear()
    client.publish_markdown("Title", "Body")
    assert "description" not in sent["json"]["article"]  # type: ignore[index]


def test_the_article_before_a_number_follows_how_it_is_spoken():
    """Live article: "instead of forcing an 180B parameter model"."""
    from ghos_v6.content_adapters import fix_indefinite_article

    assert fix_indefinite_article("forcing an 180B parameter model") == (
        "forcing a 180B parameter model"
    )
    # Numbers that are spoken with a vowel sound keep "an", and a missing one
    # is added - "eight", "eighteen" and "eighty" all start with a vowel.
    assert fix_indefinite_article("an 8B model") == "an 8B model"
    assert fix_indefinite_article("a 8B model") == "an 8B model"
    assert fix_indefinite_article("an 18B model") == "an 18B model"
    assert fix_indefinite_article("an 11B model") == "an 11B model"
    # "1100" reads two ways, so the fix keeps its hands off.
    assert fix_indefinite_article("an 1100 token window") == "an 1100 token window"
    # Prose the fix has no business in stays byte-identical.
    assert fix_indefinite_article("we waited an hour") == "we waited an hour"
    code = "```\nan 180B\n```"
    assert fix_indefinite_article(code) == code


def test_the_daily_project_article_sends_a_description_without_the_label(monkeypatch):
    """Article 5214941 was indexed as "TL;DR: Americas Launcher sits on top…".

    The brief article got a description in a31e2066; the project article goes
    through publish_article() and still let dev.to scrape paragraph one.
    """
    from ghos_v6 import platforms

    sent: dict[str, object] = {}

    class _Response:
        status_code = 201

        def json(self):
            return {"id": 7, "url": "https://dev.to/x"}

    monkeypatch.setattr(
        platforms.DevToClient, "_request",
        lambda self, method, url, **kw: (sent.update(kw), _Response())[1],
    )
    monkeypatch.setattr(platforms, "build_devto_body", lambda record, generated: (
        '> **TL;DR:** Americas Launcher sits on top of your unpacked game files.\n\n'
        '> **Best for:** Windows developers.\n\n## What it is\n\nDetails.\n'
    ))
    record = {"full_name": "isaac-btw/AmericasLauncher", "name": "AmericasLauncher",
              "url": "https://github.com/isaac-btw/AmericasLauncher", "language": "C#",
              "stars": 2461, "forks": 188}
    platforms.DevToClient("key").publish_article(record, {"article_markdown": "x"})
    description = sent["json"]["article"]["description"]  # type: ignore[index]
    assert description.startswith("Americas Launcher sits"), description
    assert "TL;DR" not in description


def test_a_rerender_replaces_the_broken_description(monkeypatch):
    from ghos_v6 import platforms

    sent: dict[str, object] = {}

    class _Response:
        status_code = 200

        def json(self):
            return {"id": 7}

    monkeypatch.setattr(
        platforms.DevToClient, "_request",
        lambda self, method, url, **kw: (sent.update(kw), _Response())[1],
    )
    monkeypatch.setattr(platforms, "build_devto_body", lambda record, generated: (
        '> **TL;DR:** WSM manages a virtualized macOS runtime.\n\n## What it is\n\nDetails.\n'
    ))
    record = {"full_name": "mxhm11cr/wsm", "name": "WSM",
              "url": "https://github.com/mxhm11cr/wsm", "language": "C#"}
    platforms.DevToClient("key").update_article(5214941, record, {"article_markdown": "x"})
    assert sent["json"]["article"]["description"].startswith("WSM manages")  # type: ignore[index]
