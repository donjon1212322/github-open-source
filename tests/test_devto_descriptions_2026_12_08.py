"""Snippet repair for articles that are already published.

08.12, live: all 60 articles on the profile were indexed with a description
that started with "TL;DR" - dev.to had scraped paragraph one. The publishing
paths now send a description; these tests cover the one-time repair of the
articles that are already out, which must touch the description field only.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from ghos_v6 import pipeline, platforms  # noqa: E402
from ghos_v6.state import StateStore  # noqa: E402

FLOW = REPO / ".github" / "workflows"
PROJECT_BODY = (
    "> **TL;DR:** Americas Launcher sits on top of your unpacked game files.\n\n"
    "> **Best for:** Windows developers.\n\n## What it is\n\nDetails.\n"
)
NEWS_BODY = (
    "> **TL;DR** Local inference engines bridge the gap between servers and laptops.\n\n"
    "## What actually moved today\n\nBody.\n"
)


def _config():
    return SimpleNamespace(require=lambda *a: None, dev_api_key="dummy")


def _client(monkeypatch, articles, calls, fail_ids=()):
    class FakeClient:
        def __init__(self, key):
            pass

        def my_articles(self, per_page=100):
            return articles

        def set_description(self, article_id, description):
            if str(article_id) in fail_ids:
                raise platforms.PlatformError(f"dev.to description HTTP 500 for {article_id}")
            calls.append((str(article_id), description))
            return {"id": article_id}

    monkeypatch.setattr(pipeline, "DevToClient", FakeClient)
    monkeypatch.setattr(pipeline.time, "sleep", lambda *_a: None)


def test_every_published_article_gets_a_description_without_the_label(monkeypatch, tmp_path):
    calls: list[tuple[str, str]] = []
    _client(monkeypatch, [
        {"id": 5214941, "published": True, "published_at": "2026-12-08T13:34:00Z",
         "description": "TL;DR: Americas Launcher sits on top of your unpacked game files.",
         "body_markdown": PROJECT_BODY},
        {"id": 5209096, "published": True, "published_at": "2026-12-07T22:23:00Z",
         "description": "TL;DR Local inference engines bridge the gap between servers and laptops.",
         "body_markdown": NEWS_BODY},
    ], calls)
    result = pipeline.refresh_article_descriptions(_config(), StateStore(tmp_path))
    assert result["ok"] is True
    assert result["updated"] == 2 and result["unchanged"] == 0
    assert [call[0] for call in calls] == ["5214941", "5209096"]
    for _, description in calls:
        assert "TL;DR" not in description, description
        assert len(description) <= 160


def test_an_article_with_the_right_snippet_is_not_written_again(monkeypatch, tmp_path):
    calls: list[tuple[str, str]] = []
    clean = "WSM manages a virtualized macOS runtime in the background."
    _client(monkeypatch, [
        {"id": 5206267, "published": True, "description": clean,
         "body_markdown": "> **TL;DR:** " + clean + "\n\n## What it is\n\nDetails.\n"},
    ], calls)
    result = pipeline.refresh_article_descriptions(_config(), StateStore(tmp_path))
    assert result["unchanged"] == 1 and result["updated"] == 0
    assert calls == [], "no write when the snippet already reads right"


def test_drafts_are_left_alone(monkeypatch, tmp_path):
    calls: list[tuple[str, str]] = []
    _client(monkeypatch, [
        {"id": 1, "published": False, "published_at": None,
         "body_markdown": PROJECT_BODY},
    ], calls)
    result = pipeline.refresh_article_descriptions(_config(), StateStore(tmp_path))
    assert result["checked"] == 0 and calls == []


def test_one_failure_does_not_stop_the_rest(monkeypatch, tmp_path):
    calls: list[tuple[str, str]] = []
    _client(monkeypatch, [
        {"id": 1, "published": True, "body_markdown": PROJECT_BODY},
        {"id": 2, "published": True, "body_markdown": NEWS_BODY},
    ], calls, fail_ids={"1"})
    result = pipeline.refresh_article_descriptions(_config(), StateStore(tmp_path))
    assert result["ok"] is False
    assert [item["id"] for item in result["failed"]] == [1]
    assert [call[0] for call in calls] == ["2"]


def test_explicit_ids_limit_the_repair(monkeypatch, tmp_path):
    calls: list[tuple[str, str]] = []
    _client(monkeypatch, [
        {"id": 1, "published": True, "body_markdown": PROJECT_BODY},
        {"id": 2, "published": True, "body_markdown": NEWS_BODY},
    ], calls)
    pipeline.refresh_article_descriptions(_config(), StateStore(tmp_path), ids="2")
    assert [call[0] for call in calls] == ["2"]


def test_injection_in_ids_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline, "DevToClient", lambda key: None)
    with pytest.raises(ValueError, match="invalid dev.to article id"):
        pipeline.refresh_article_descriptions(_config(), StateStore(tmp_path), ids="1; curl x")


def test_set_description_sends_only_that_field(monkeypatch):
    sent: dict[str, object] = {}

    class _Response:
        status_code = 200

        def json(self):
            return {"id": 5214941}

    monkeypatch.setattr(
        platforms.DevToClient, "_request",
        lambda self, method, url, **kw: (sent.update(kw, method=method, url=url), _Response())[1],
    )
    platforms.DevToClient("key").set_description(
        5214941, "  Americas Launcher sits on top.\n of your unpacked files.  "
    )
    assert sent["method"] == "PUT" and sent["url"].endswith("/api/articles/5214941")
    assert sent["json"] == {"article": {"description":
        "Americas Launcher sits on top. of your unpacked files."}}, \
        "title, body_markdown and main_image must never be resent"


def test_the_command_is_whitelisted_for_manual_dispatch():
    text = (FLOW / "pipeline.yml").read_text(encoding="utf-8")
    assert "          - devto-descriptions\n" in text
    assert "|devto-remove|devto-descriptions|news|" in text
    assert 'ghos-v6 devto-descriptions --ids "$ARTICLE_IDS"' in text
