"""Owner 06.12: dev.to is the only surface that compounds - make it searchable.

Three changes, each pinned here:

* article tags come from dev.to's own measured tag vocabulary, in its order;
* the article title carries a phrase people actually search for;
* the weekly report names the best articles, so a working title is visible
  instead of being averaged away.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ghos_v6 import platform_stats
from ghos_v6.content_adapters import (
    _DEVTO_TAG_RANK,
    build_devto_title,
    devto_tags,
)


def record(**over) -> dict:
    base = {"name": "SoduWork", "full_name": "owner/SoduWork", "language": "Rust",
            "category": "DevTools", "topics": [], "description": "A tiny build cache."}
    base.update(over)
    return base


def test_only_tags_that_exist_on_dev_to_are_used():
    """A tag dev.to does not serve is a tag page nobody browses."""
    tags = devto_tags(record(language="C++", category="Games",
                             topics=["emulator", "compatibility-layer"],
                             description="Run console games natively"))
    assert tags, "a post must never go out with zero tags"
    for tag in tags:
        assert tag in _DEVTO_TAG_RANK, tag


def test_the_language_tag_is_second_when_dev_to_has_it():
    tags = devto_tags(record(language="Python"))
    assert tags[0] == "opensource"
    assert tags[1] == "python"


def test_a_language_without_a_dev_to_tag_does_not_invent_one():
    assert devto_tags(record(language="Lean", category="Mathematics",
                             description="Formal proof")) == ["opensource"]


def test_tags_follow_the_platform_ranking_not_the_field_order():
    """dev.to ranks "ai" #1 and "security" #11, so "ai" is printed first."""
    tags = devto_tags(record(language="Python", category="", topics=["security", "ai"],
                             description="Static analysis"))
    assert tags == ["opensource", "python", "ai", "security"], tags


def test_a_word_the_project_uses_earns_a_tag():
    tags = devto_tags(record(language="Go", category="", description="MCP server for Postgres"))
    assert "mcp" in tags and "postgres" in tags, tags


def test_no_more_than_four_tags():
    tags = devto_tags(record(language="Python", category="AI",
                             topics=["docker", "kubernetes", "llm", "mcp", "api"],
                             description="Agents for Postgres on Linux"))
    assert len(tags) == 4, tags


def test_the_title_carries_a_searched_phrase_exactly_once():
    title = build_devto_title(
        record(), {"hook": "a tiny build cache", "summary": "s"}
    )
    assert title.endswith("(open source)")
    assert title.lower().count("open source") == 1


def test_an_existing_phrase_is_not_duplicated():
    title = build_devto_title(
        record(),
        {"hook": "h", "summary": "s",
         "surfaces": {"seo_title": "SoduWork: a self-hosted build cache for Rust teams"}},
    )
    assert "open source" not in title.lower()
    assert title.startswith("SoduWork: a self-hosted")


def test_a_long_title_is_left_alone():
    long_title = "SoduWork: " + "very descriptive words about the build cache " * 2
    title = build_devto_title(record(), {"hook": "h", "summary": "s",
                                         "article_title": long_title.strip()})
    assert not title.endswith("(open source)")


NOW = datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)


def article(title: str, views: int, days_ago: int = 1) -> dict:
    stamp = (NOW - timedelta(days=days_ago)).date().isoformat()
    return {"title": title, "published_at": f"{stamp}T09:00:00Z",
            "page_views_count": views, "public_reactions_count": 1, "comments_count": 0}


class FakeDevTo:
    configured = True

    def __init__(self, articles):
        self.articles = articles

    def published_articles(self, *, per_page=100, page=1):
        start = (page - 1) * per_page
        return self.articles[start:start + per_page]


def test_the_report_names_the_best_articles():
    stats = platform_stats.devto_stats(FakeDevTo([
        article("SoduWork: AI agents that finish the job (open source)", 120),
        article("clipy: never lose what you copied (open source)", 45),
        article("Lyra: a tiny Rust renderer (open source)", 12),
    ]), now=NOW)
    assert [a["views"] for a in stats["top_articles"]] == [120, 45, 12]
    assert stats["top_articles"][0]["title"].startswith("SoduWork")


def test_only_three_articles_are_named():
    rows = [article(f"Post {i} (open source)", i * 10) for i in range(1, 8)]
    stats = platform_stats.devto_stats(FakeDevTo(rows), now=NOW)
    assert len(stats["top_articles"]) == 3
    assert [a["views"] for a in stats["top_articles"]] == [70, 60, 50]


def test_without_views_no_article_is_named():
    stats = platform_stats.devto_stats(FakeDevTo([
        {"title": "x", "published_at": NOW.date().isoformat() + "T09:00:00Z",
         "public_reactions_count": 2, "comments_count": 0},
    ]), now=NOW)
    assert stats["views_available"] is False
    assert stats["top_articles"] == []


def test_the_report_line_shows_the_best_title():
    store_data = {"external_stats": [{
        "date": "2026-12-06", "version": platform_stats.SAMPLE_VERSION,
        "devto": {"ok": True, "window_days": 30, "articles": 3, "views": 177,
                  "views_per_article": 59.0, "views_available": True,
                  "reactions": 3, "comments": 0, "complete": True,
                  "top_articles": [{"title": "SoduWork: <b>agents</b>", "views": 120,
                                    "reactions": 1}]},
        "bluesky": {"ok": False, "reason": "not_configured"},
    }]}

    class Store:
        data = store_data

    text = "\n".join(platform_stats.report_lines(Store(), now=NOW))
    assert "SoduWork" in text and "120 views" in text
    # A title is data, not markup: it must not be able to break the report HTML.
    assert "<b>agents</b>" not in text


def test_the_project_name_leads_when_the_surface_title_left_it_out():
    """Read off the live profile 06.12: "Run AI models locally - C++ inference
    engine for consumer hardware" carried no project name at all, so a search
    for the repository itself found everyone else's page."""
    title = build_devto_title(
        record(name="Strata", full_name="Niko1221/Strata"),
        {"surfaces": {"seo_title": "Run AI models locally in C++ on consumer hardware"}},
    )
    assert title.startswith("Strata: "), title


def test_the_name_is_not_put_twice():
    title = build_devto_title(
        record(name="Strata", full_name="Niko1221/Strata"),
        {"surfaces": {"seo_title": "Strata: run local LLMs on consumer hardware"}},
    )
    assert title.lower().count("strata") == 1, title


def test_a_title_that_would_overflow_keeps_its_measured_shape():
    """Prefixing a long surface title would cut the phrase off instead."""
    long_title = "Kubernetes observability for small teams without a platform crew"
    title = build_devto_title(
        record(name="Observability", full_name="x/observability"),
        {"surfaces": {"seo_title": long_title}},
    )
    assert len(title) <= 80, title
