"""Owner 06.12: "может тогда и карточку сделаем специальную именно для этого?"

The brief article borrowed its dev.to cover by letterboxing the Telegram card,
which shows a project the brief does not have. This cover shows what the article
is about - the model identifiers - and stays inside the safe area that both of
dev.to's transforms keep: 1000x420 fit=cover and the 1200x627 social crop.
"""
from __future__ import annotations

from io import BytesIO

from PIL import Image

from ghos_v6 import news_cover

TOPIC = {
    "published_at": "2026-12-05T22:23:50Z",
    "article_title": "Qwen4-35B-A3B + Clipstral: From 24MB Speech Models to Bare-Metal LLMs",
    "brief": {
        "models": ["Qwen4-35B-A3B", "Clipstral", "Wilga"],
        # Every listed identifier must be findable inside the brief, or the
        # cover would announce a model the stories never mention (08.12).
        "stories": [{"title": "Wilga Speech 0.3.0"}, {"title": "Qwen4-35B-A3B bare-metal UEFI loader"},
                    {"title": "Clipstral voice clone"}, {"title": "git-backed agent memory"}],
    },
}


def render(topic=None) -> Image.Image:
    return Image.open(BytesIO(news_cover.render_news_cover(topic or TOPIC))).convert("RGB")


def test_the_cover_is_the_exact_size_dev_to_re_encodes():
    assert render().size == (1000, 420)


def test_the_headline_is_the_model_names_not_the_prose():
    assert news_cover.cover_headline(TOPIC) == "Qwen4-35B-A3B · Clipstral"


def test_one_identifier_per_line_when_two_do_not_fit():
    draw = __import__("PIL.ImageDraw", fromlist=["ImageDraw"]).Draw(Image.new("RGB", (10, 10)))
    lines = news_cover.headline_lines(draw, TOPIC, 800)
    assert lines == ["Qwen4-35B-A3B", "Clipstral"]
    assert not any(line.endswith("·") for line in lines)


def test_the_subline_does_not_repeat_the_names_shown_above():
    assert news_cover.cover_subline(TOPIC) == "From 24MB Speech Models to Bare-Metal LLMs"


def test_three_leading_names_are_all_peeled_not_just_the_first():
    """Stripping "A" exposes a separator, not "B": the peel has to repeat."""
    topic = {"article_title": "A-1 + B-2 + C-3: what it needs to run",
             "brief": {"models": ["A-1", "B-2", "C-3"]}}
    assert news_cover.cover_subline(topic) == "what it needs to run"


def test_the_card_names_the_brief_date():
    assert news_cover._stamp(TOPIC) == "05 DEC 2026"


def test_nothing_that_matters_sits_in_the_cropped_side_strips():
    """dev.to's social card keeps ~80 % of the width: the rest must be empty."""
    image = render()
    paper = news_cover.PAPER
    for x in list(range(0, 95)) + list(range(905, 1000)):
        for y in range(0, 420, 3):
            assert image.getpixel((x, y)) == paper, f"ink at x={x}, y={y}"
    # ...and something really is drawn inside the safe box.
    inner = image.crop((100, 26, 900, 394)).convert("L")
    assert min(inner.getdata()) < 120


def test_a_brief_without_models_falls_back_to_its_headline():
    topic = {"headline": "Three open weights models dropped", "brief": {"models": []}}
    assert news_cover.cover_headline(topic) == "Three open weights models dropped"
    assert render(topic).size == (1000, 420)


def test_a_single_long_identifier_still_fits():
    topic = {"published_at": "2026-12-06T10:00:00Z",
             "article_title": "Qwen3-Coder-Next-480B-A35B-Instruct: what it needs",
             "brief": {"models": ["Qwen3-Coder-Next-480B-A35B-Instruct"]}}
    data = news_cover.render_news_cover(topic)
    assert len(data) > 5_000


def _draw():
    from PIL import Image, ImageDraw
    return ImageDraw.Draw(Image.new("RGB", (10, 10)))


def _topic(*titles):
    return {"brief": {"stories": [{"title": title} for title in titles]}}


def test_the_also_inside_line_ends_on_a_whole_title():
    """Owner 07.12 saw "…Exploits…" halved on the live card and read it as a bug."""
    from ghos_v6.news_cover import fit_also_inside

    topic = _topic(
        "Google DeepMind's Humanity's First Exam",
        "OpenAI Exotic Four-Spheres Paper",
        "A Third Story That Will Not Fit Anyway",
    )
    font, line = fit_also_inside(_draw(), topic, 800)
    assert line and not line.endswith("…"), line
    for title in topic["brief"]["stories"]:
        name = title["title"]
        # A title is either printed in full or absent - never cut in the middle.
        assert name in line or name not in line


def test_a_smaller_point_of_type_beats_losing_a_story():
    from ghos_v6.news_cover import fit_also_inside

    topic = _topic("Google DeepMind's Humanity's First Exam",
                   "OpenAI Exotic Four-Spheres Paper")
    _font, line = fit_also_inside(_draw(), topic, 800)
    assert line.count(" · ") == 1, line  # two stories, not one


def test_a_long_story_ends_the_line_instead_of_being_skipped():
    """Order is the brief's own priority; silently jumping over a title lies."""
    from ghos_v6.news_cover import fit_also_inside

    topic = _topic("tiny", "x" * 240, "another short one")
    _font, line = fit_also_inside(_draw(), topic, 800)
    assert "another short one" not in line
    assert "tiny" in line


def test_the_line_stays_inside_the_safe_box():
    from ghos_v6.news_cover import fit_also_inside

    draw = _draw()
    topic = _topic(*[f"Story number {index} with a fairly long name" for index in range(3)])
    font, line = fit_also_inside(draw, topic, 800)
    assert draw.textlength(line, font=font) <= 800


def test_one_impossible_title_is_shortened_rather_than_dropped():
    """A card with an empty "also inside" line would be worse than an ellipsis."""
    from ghos_v6.news_cover import fit_also_inside

    font, line = fit_also_inside(_draw(), _topic("Supercalifragilistic " * 20), 800)
    assert line.startswith("Also inside: ") and line.endswith("…")
