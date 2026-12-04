"""Owner 04.12: "поисковые формулировки в первой строке".

The channel report found that 42 % of subscribers arrive from Telegram search,
yet the first bold line of a post often opened with "Meet X" or with a scene -
phrases nobody types into a search box. The line now opens with the query a
developer would actually use, and the voice of the rest of the line is kept.
"""
from __future__ import annotations

from ghos_v6.Gemini import (
    ensure_searchable_hook,
    hook_opens_searchable,
    normalize_project_content,
)


def test_a_scene_opening_gets_the_product_name_in_front():
    hook = "You are debugging an API at 2 a.m. and the logs tell you nothing."
    candidate = {
        "language": "Python",
        "description": "A drop-in replacement for Postman that runs in your terminal.",
    }
    out = ensure_searchable_hook(hook, candidate)
    assert out.startswith("Open-source alternative to Postman — "), out
    assert "logs tell you nothing." in out


def test_a_launch_announcement_is_not_a_first_line():
    """"Meet X, a ..." is the model's favourite opening and the least searchable."""
    out = ensure_searchable_hook(
        "Meet leonida, a tiny game engine that fits in your pocket.",
        {"language": "Zig", "topics": ["game-engine"]},
    )
    assert out == "Open-source Zig game engine that fits in your pocket."


def test_a_lead_in_without_a_comma_is_still_a_lead_in():
    out = ensure_searchable_hook("Introducing proxy that hides your IP from trackers.", {"language": "Go"})
    assert out == "Open-source Go tool that hides your IP from trackers.", out


def test_the_products_own_category_noun_is_promoted_into_the_head():
    """The noun the model uses for the category IS the search query."""
    out = ensure_searchable_hook("Meet clipy, a screen recorder for AI agents.", {"language": "Rust"})
    assert out == "Open-source Rust screen recorder for AI agents."


def test_a_hook_that_already_reads_like_a_query_is_left_alone():
    for hook in (
        "Open-source alternative to Loom for recording demo videos.",
        "A self-hosted alternative to Notion for engineering teams.",
        "Static site generator with zero config for docs.",
        "CLI that turns a folder of screenshots into a searchable index.",
    ):
        assert ensure_searchable_hook(hook, {"language": "Rust"}) == hook


def test_the_line_stays_one_sentence_under_the_formatter_limit():
    out = ensure_searchable_hook(
        "Record your screen and feed the transcript, clicks, and screenshots directly "
        "into Claude Code or Cursor so the agent can replay the whole bug.",
        {"language": "Rust", "category": "developer-tools"},
    )
    assert len(out) <= 150, len(out)
    assert "…" not in out
    assert out.startswith("Open-source Rust dev tool — Record your screen"), out


def test_normalize_applies_the_rule_to_whatever_the_model_returned():
    candidate = {
        "name": "victory-fork",
        "language": "C#",
        "description": "A gaming overlay for stats.",
        "readme": "VictorY is an open-source alternative to Overwolf.",
    }
    result = normalize_project_content(
        {"hook": "Overlay your game with live match stats.", "category": "games"},
        candidate,
        llm_used=True,
    )
    assert result["hook"].startswith("Open-source alternative to Overwolf"), result["hook"]


def test_an_empty_hook_does_not_become_a_bare_prefix():
    assert ensure_searchable_hook("", {"language": "Go"}) == ""


def test_the_language_alone_is_enough_to_open_searchable():
    assert hook_opens_searchable("Rust CLI for reading Parquet files")
    assert hook_opens_searchable("Self-hosted analytics without cookies")
    assert not hook_opens_searchable("Meet clipy, a recorder")
    # A category noun inside a launch announcement does not make the line
    # searchable: the reader's query has to come first.
    assert not hook_opens_searchable("Introducing proxy that hides your IP")


def test_the_category_noun_comes_from_github_topics_not_from_the_model():
    """Topics are the author's own words for what the project is."""
    out = ensure_searchable_hook(
        "Fetch files over HTTP, BitTorrent and FTP in one app.",
        {"language": "Python", "topics": ["bittorrent", "download-manager"]},
    )
    assert out.startswith("Open-source Python download manager — "), out


def test_acronyms_stay_uppercase_in_the_search_head():
    out = ensure_searchable_hook(
        "Connect your coding agent to Chrome DevTools.",
        {"language": "TypeScript", "topics": ["chrome", "mcp-server"]},
    )
    assert out.startswith("Open-source TypeScript MCP server — "), out


def test_a_kind_the_line_already_says_is_not_repeated_in_the_head():
    out = ensure_searchable_hook(
        "Eleven modular Claude skills scan charts and simulate trades.",
        {"language": "Python", "topics": ["claude-skills"]},
    )
    assert "skills — Eleven modular Claude skills" not in out
