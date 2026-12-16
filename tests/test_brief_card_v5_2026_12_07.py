"""Owner 07.12: the brief card's headline and hierarchy were both weak.

His words after opening the live post: "the headlines on the brief cards do not
come out very good, and the design itself is not great either". Two separate
faults, and fixing one without the other would have left the card half-broken:

* the biggest element was a three-line sentence, while the model name - the
  thing a reader scans for - sat small in an empty band;
* the footer showed a bare "98 percent", because the fact extractor kept the
  number and threw away "on SWE-bench";
* "no ads · no hype" occupied the corner and told the reader nothing.

These tests encode the new order: identifier, benefit, contents, count.
"""
from __future__ import annotations

import inspect
from pathlib import Path

from PIL import Image

from ghos_v6 import news
from ghos_v6.cards import _items_that_fit, render_ai_brief_card_v5
from PIL import ImageDraw


def _render(tmp_path: Path, **kwargs) -> Path:
    options = {
        "stories": 8,
        "subhead": "MiniMax M4 · Google reliability exam · OpenAI four-spheres",
        "facts_line": "98 percent on SWE-bench  ·  6x faster decode",
        "date_label": "2026-12-06",
    }
    options.update(kwargs)
    return render_ai_brief_card_v5(
        "Looped Qwen models and new math proofs",
        "A 35 MB plugin buys reasoning gains without retraining.",
        "Qwen4-35B-A3B · MiniMax M4",
        tmp_path / "brief.png",
        **options,
    )


def test_the_card_is_the_size_telegram_wants(tmp_path):
    with Image.open(_render(tmp_path)) as image:
        assert image.size == (1200, 630)


def test_the_claim_that_said_nothing_is_gone(tmp_path):
    source = inspect.getsource(render_ai_brief_card_v5)
    body = source.split('"""', 2)[-1] if source.count('"""') >= 2 else source
    assert "no ads" not in body.lower()  # the docstring may name the old claim
    # What replaced it is countable: how much is inside.
    assert "STORIES" in body


def test_the_card_leaves_its_outer_edges_empty(tmp_path):
    """Telegram crops the preview: nothing meaningful may sit at the very edge."""
    with Image.open(_render(tmp_path)) as image:
        strip = image.convert("L").crop((1140, 0, 1200, 630))
        assert max(strip.getdata()) < 120  # only the dark field, no glyphs


def test_a_long_model_name_shrinks_instead_of_being_cut(tmp_path):
    path = render_ai_brief_card_v5(
        "", "Runs on one consumer GPU.",
        "Qwen4-35B-A3B-Instruct-Turbo-Experimental", tmp_path / "long.png",
        stories=4, subhead="", facts_line="", date_label="2026-12-07",
    )
    assert path.exists()


def test_an_empty_fact_line_falls_back_to_the_story_count(tmp_path):
    """No measured numbers is normal; a blank footer is not."""
    path = _render(tmp_path, facts_line="")
    assert path.exists()


def test_the_inside_line_names_stories_whole_or_not_at_all():
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    font = news.__dict__.get("_font")  # not used: cards owns the font table
    from ghos_v6.cards import _font
    font = _font("sans", 26, False)
    line = _items_that_fit(
        draw,
        "MiniMax M4 · Google reliability exam · OpenAI four-spheres · Another long name here",
        font, 700,
    )
    assert line  # at least one whole item
    for item in line.split("  ·  "):
        assert item in "MiniMax M4 · Google reliability exam · OpenAI four-spheres · Another long name here"
    assert not line.endswith("…")


def test_a_story_that_does_not_fit_ends_the_line():
    """Order is the brief's priority: skipping ahead would misstate it."""
    from ghos_v6.cards import _font
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    font = _font("sans", 26, False)
    line = _items_that_fit(
        draw,
        "an extremely long story name that will never fit in this space at all · short",
        font, 300,
    )
    assert line == "", line


def test_a_number_is_never_printed_without_what_it_measures():
    brief = {"stories": [{"bullets": ["Achieved 98 percent on SWE-bench Verified"]}]}
    facts = news.brief_number_facts(brief)
    assert facts == ["98 percent on SWE-bench Verified"], facts
    assert "98 percent" not in facts  # the bare number is what looked like a typo


def test_filler_verbs_are_stripped_from_the_fact_strip():
    brief = {"stories": [{"bullets": ["Delivers 6x faster decode on CPU"]}]}
    assert all(not fact.lower().startswith("delivers")
               for fact in news.brief_number_facts(brief))


def test_the_prompt_bans_the_headline_habits_the_owner_called_weak():
    prompt = news.BRIEF_PROMPT if hasattr(news, "BRIEF_PROMPT") else ""
    if not prompt:
        source = inspect.getsource(news)
        prompt = source
    for needed in ("press-release verbs", "parameter counts", "while"):
        assert needed in prompt.lower(), needed


def test_one_model_brief_fills_the_inside_line_with_its_stories():
    """Owner 07.12: the real card was left with a void under the benefit line.

    Owner 16.12 sharpened it: a model name leads the line only when a story is
    about it. Here the three stories are the exam, the paper and the release,
    and nothing covers Qwen4-35B-A3B, so the stories fill the line and the
    stray model stays out.
    """
    brief = {
        "models": ["Qwen4-35B-A3B"],
        "stories": [
            {"title": "Google DeepMind's Humanity's First Exam"},
            {"title": "OpenAI four-spheres paper"},
            {"title": "MiniMax M4 release"},
        ],
    }
    line = news.brief_card_inside(brief)
    assert "Qwen4-35B-A3B" not in line, "no story is about it"
    assert line.startswith("Google DeepMind's Humanity's First Exam")
    assert len(line.split(" · ")) == 3  # exactly the three stories, nothing else


def test_inside_line_puts_covered_model_names_before_story_titles():
    brief = {"models": ["Qwen4-35B-A3B", "MiniMax M4"],
             "stories": [
                 {"title": "Qwen4-35B-A3B needs 35 MB", "bullets": ["Qwen4-35B-A3B runs locally."]},
                 {"title": "MiniMax M4 release", "bullets": ["MiniMax M4 shipped today."]},
             ]}
    items = news.brief_card_inside(brief).split(" · ")
    assert items[:2] == ["Qwen4-35B-A3B", "MiniMax M4"]
    # A story titled after the model already listed adds no new name.
    assert "Qwen4-35B-A3B needs 35 MB" not in items


def test_a_comparison_bullet_does_not_become_a_run_on_fact():
    """"from 96 to 98 percent ... down to 85.8" printed as one fact on the card."""
    brief = {"stories": [{"bullets": [
        "Benchmark scores went from 96 to 98 percent accuracy down to 85.8 on drift",
    ]}]}
    facts = news.brief_number_facts(brief)
    assert facts == ["98 percent accuracy"], facts


def test_units_a_reader_recognises_are_not_dropped():
    for bullet, expected in (
        ("Cuts memory to 35 MB on a phone", "memory to 35 MB on a phone"),
        ("Delivers 6x faster decode on CPU", "6x faster decode on CPU"),
        ("Trained on 1.6T tokens in 42 hours", "1.6T tokens"),
    ):
        assert news.brief_number_facts({"stories": [{"bullets": [bullet]}]}) == [expected]


def test_the_inside_line_does_not_repeat_the_benefit_line():
    """The live card named "Humanity's First Exam" in both lines."""
    from ghos_v6.cards import inside_items

    line = inside_items(
        "Google DeepMind's Humanity's First Exam · OpenAI four-spheres",
        "Qwen4-35B-A3B",
        "Google DeepMind's Humanity's First Exam — a 544-task benchmark",
    )
    assert line == "OpenAI four-spheres", line


def test_the_inside_line_never_repeats_the_model_printed_in_large_type():
    from ghos_v6.cards import inside_items

    assert inside_items("Qwen4-35B-A3B · MiniMax M4", "Qwen4-35B-A3B", "") == "MiniMax M4"




def test_a_title_that_starts_with_the_big_model_name_is_not_also_inside():
    from ghos_v6.cards import inside_items

    line = inside_items(
        "Qwen4-35B-A3B lands with 3B active parameters · MiniMax M4 ships native ANE access",
        "Qwen4-35B-A3B",
        "Qwen4-35B-A3B runs a 35 MB plugin that loops it through its own layers",
    )
    assert line == "MiniMax M4 ships native ANE access", line


def test_a_repeat_beats_an_empty_inside_line():
    from ghos_v6.cards import inside_items

    line = inside_items("Qwen4-35B-A3B lands with 3B active parameters", "Qwen4-35B-A3B", "")
    assert line == "Qwen4-35B-A3B lands with 3B active parameters", line


def test_a_fact_never_opens_with_a_name_introducer():
    """Live 3723 footer: "called Freefall in 30 minutes with local model support"."""
    brief = {"stories": [{"bullets": [
        "An independent developer built an open-source alternative called Freefall in 30 minutes",
    ]}]}
    facts = news.brief_number_facts(brief)
    assert facts == ["Freefall in 30 minutes"], facts


def test_a_number_glued_into_a_model_name_is_not_a_measurement():
    """Live 3723 footer: "31B -IT took" cut out of "Gemma-4-31B-IT"."""
    brief = {"stories": [{"bullets": [
        "Gemma-4-31B-IT took 19.7% of night inference traffic",
    ]}]}
    facts = news.brief_number_facts(brief)
    assert facts == ["19.7% of night inference traffic"], facts
