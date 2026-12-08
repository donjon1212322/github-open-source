"""Owner 06.12, option B: keep the brief articles on dev.to, but make them findable.

Read off the live profile: 27 of our 100 dev.to articles are brief round-ups.
They are the longest text we publish, and they had **zero outbound links** and
titles like "Navigating Apple Neural Engine Bypasses" - no model name, no next
step, nothing for a search engine to match.
"""
from __future__ import annotations

from ghos_v6.content_adapters import (
    news_article_title,
    related_devto_articles,
    with_news_links,
)

BRIEF = {
    "headline": "Navigating Apple Neural Engine Bypasses and New Open Weights",
    "models": ["Qwen4-35B-A3B", "Clipstral"],
    # 08.12: a title may only lead with a name a story covers.
    "stories": [
        {"title": "Qwen4-35B-A3B on Apple silicon", "models": ["Qwen4-35B-A3B"]},
        {"title": "Clipstral voice clone", "models": ["Clipstral"]},
    ],
}


def test_the_model_name_leads_the_title():
    title = news_article_title("Navigating Apple Neural Engine Bypasses", BRIEF)
    assert title.startswith("Qwen4-35B-A3B"), title


def test_a_title_that_already_names_the_model_is_left_alone():
    title = news_article_title("Qwen4-35B-A3B: what it takes to run locally", BRIEF)
    assert title == "Qwen4-35B-A3B: what it takes to run locally"


def test_a_title_without_models_is_returned_unchanged():
    title = news_article_title("Three open weights models dropped", {"models": []})
    assert title == "Three open weights models dropped"


def test_a_third_model_name_is_dropped_before_the_title_becomes_unreadable():
    brief = {"models": ["Qwen4-35B-A3B", "Clipstral", "Wilga", "Ergo"]}
    title = news_article_title(
        "A very long round-up headline about several open weights releases today", brief
    )
    assert len(title) <= 100, title
    assert title.count(":") == 1, title


def test_a_project_we_wrote_about_is_linked_and_a_short_name_is_not():
    markdown = "Today we look at llm.asm and Strata. Go is not a project here."
    records = [
        {"name": "llm.asm", "articles": {"devto": {"url": "https://dev.to/x/llm-1"}}},
        {"name": "Strata", "articles": {"devto": {"url": "https://dev.to/x/strata-2"}}},
        {"name": "Go", "articles": {"devto": {"url": "https://dev.to/x/go-3"}}},
        {"name": "Unmentioned", "articles": {"devto": {"url": "https://dev.to/x/u-4"}}},
    ]
    linked = related_devto_articles(markdown, records)
    assert [name for name, _ in linked] == ["llm.asm", "Strata"]


def test_a_project_without_a_devto_article_is_not_linked():
    records = [{"name": "Lyra", "articles": {}}]
    assert related_devto_articles("We liked Lyra", records) == []


def test_the_links_block_is_added_once_and_always_points_somewhere():
    once = with_news_links("## The model watch\n\nA thousand words.", [])
    assert "https://t.me/GitHub_Open_Source" in once
    assert "Suggest it in the comments" in once
    twice = with_news_links(once, [])
    assert twice.count("## Where to go next") == 1


def test_the_block_links_our_own_write_up_when_the_text_names_it():
    records = [{"name": "llm.asm", "articles": {"devto": {"url": "https://dev.to/x/llm-1"}}}]
    body = with_news_links("A story about llm.asm and its 14 KB binary.", records)
    assert "https://dev.to/x/llm-1" in body
    assert "llm.asm — our write-up" in body


def test_the_links_block_stops_at_three_write_ups():
    """A round-up that names eight projects must not become a link farm."""
    names = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot"]
    markdown = "We looked at " + ", ".join(names) + " today."
    records = [{"name": name, "articles": {"devto": {"url": f"https://dev.to/x/{name}-1"}}}
               for name in names]
    linked = related_devto_articles(markdown, records)
    assert len(linked) == 3, linked


def test_the_channel_link_is_not_printed_twice_when_the_brief_already_has_it():
    """Owner 07.12: the live article linked the channel twice in one screen.

    The brief's own closing paragraph sends the reader to the channel; the
    block repeated it verbatim a few paragraphs later. A block that adds
    nothing should not be added at all.
    """
    body = "## Where this leaves us\n\nFeedback is in the channel: https://t.me/GitHub_Open_Source"
    assert with_news_links(body, []) == body


def test_an_already_linked_channel_still_gets_our_own_write_up():
    records = [{"name": "llm.asm", "articles": {"devto": {"url": "https://dev.to/x/llm-1"}}}]
    body = "llm.asm is covered. Ping us at t.me/GitHub_Open_Source"
    out = with_news_links(body, records)
    assert "https://dev.to/x/llm-1" in out
    assert out.lower().count("t.me/github_open_source") == 1


def test_the_block_still_appears_when_the_article_has_no_link_at_all():
    out = with_news_links("## The model watch\n\nA thousand words.", [])
    assert "## Where to go next" in out
    assert "https://t.me/GitHub_Open_Source" in out
