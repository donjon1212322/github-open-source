"""Owner 04.12, item C: the AI Brief must be measured, not assumed.

The brief is a fourth post a day. `metrics_command` deliberately keeps briefs
out of the project value model, so before this the report could not say a
single word about whether the brief earns its slot. These tests pin the two
halves of the answer: briefs get the same views@24h snapshot as projects, and
the weekly report compares the two medians.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from ghos_v6 import pipeline


class FakeStore:
    def __init__(self, data: dict) -> None:
        self.data = data
        self.saved = 0

    def event(self, name: str, **payload) -> None:
        self.data.setdefault("events", []).append((name, payload))

    def published_records(self):
        return list((self.data.get("published") or {}).values())

    def save(self) -> None:
        self.saved += 1


def brief(message_id: int, hours_ago: float, now: datetime) -> dict:
    return {
        "telegram_message_id": message_id,
        "published_at": (now - timedelta(hours=hours_ago)).isoformat(),
    }


def test_brief_snapshot_writes_views_into_news_topics(monkeypatch):
    now = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)
    store = FakeStore({"news_topics": [brief(555, 30, now)]})
    monkeypatch.setattr(pipeline.insights, "fetch_post_stats",
                        lambda channel, mid: {"ok": True, "views": 140, "reactions": 2,
                                              "fetched_at": now.isoformat()})
    updated = pipeline._measure_brief_views(store, "GitHub_Open_Source", now=now)
    topic = store.data["news_topics"][0]
    assert updated == 1
    assert topic["views"] == 140
    assert topic["views_history"][-1]["views"] == 140
    # 30 h old -> a measurement inside the 24-36 h window, not a projection
    assert topic["views_measured_24h"] == 140
    assert topic["views_at_24h"] > 0


def test_brief_without_message_id_is_skipped(monkeypatch):
    """An unmeasurable brief must not crash the nightly snapshot."""
    now = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)
    store = FakeStore({"news_topics": [{"published_at": now.isoformat()}]})
    monkeypatch.setattr(pipeline.insights, "fetch_post_stats",
                        lambda channel, mid: pytest.fail("must not be called"))
    assert pipeline._measure_brief_views(store, "GitHub_Open_Source", now=now) == 0


def test_brief_outside_the_window_is_projected_not_marked_measured(monkeypatch):
    now = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)
    store = FakeStore({"news_topics": [brief(556, 50, now)]})
    monkeypatch.setattr(pipeline.insights, "fetch_post_stats",
                        lambda channel, mid: {"ok": True, "views": 90, "reactions": 0,
                                              "fetched_at": now.isoformat()})
    pipeline._measure_brief_views(store, "GitHub_Open_Source", now=now)
    topic = store.data["news_topics"][0]
    assert "views_measured_24h" not in topic
    assert topic["views_at_24h"] > 0


def test_brief_measurement_does_not_touch_the_value_model():
    """Owner 04.12: measuring the brief must not change which projects are picked."""
    now = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)
    store = FakeStore({
        "news_topics": [brief(557, 25, now)],
        "published": {"owner/repo": {"name": "x", "telegram_message_id": 1}},
    })
    original = dict(store.data["published"]["owner/repo"])
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(pipeline.insights, "fetch_post_stats",
                        lambda channel, mid: {"ok": True, "views": 70, "reactions": 0,
                                              "fetched_at": now.isoformat()})
    pipeline._measure_brief_views(store, "GitHub_Open_Source", now=now)
    monkeypatch.undo()
    assert store.published_records()[0] == original


def test_brief_line_compares_medians():
    store = FakeStore({
        "news_topics": [{"views_at_24h": 95}, {"views_at_24h": 105}],
        "published": {"a": {"views_at_24h": 60}, "b": {"views_at_24h": 80}},
    })
    line = pipeline._brief_metric_line(store)
    assert "100" in line and "70" in line
    assert "above the feed" in line


def test_brief_line_says_below_when_the_brief_is_weaker():
    store = FakeStore({
        "news_topics": [{"views_at_24h": 40}],
        "published": {"a": {"views_at_24h": 90}},
    })
    assert "below the feed" in pipeline._brief_metric_line(store)


def test_no_brief_measurements_means_no_line():
    store = FakeStore({"news_topics": [], "published": {}})
    assert pipeline._brief_metric_line(store) == ""


def test_metrics_command_measures_briefs(monkeypatch):
    now = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)
    store = FakeStore({"news_topics": [brief(558, 25, now)], "published": {}})
    calls: list[int] = []

    def fake_stats(channel, mid):
        calls.append(mid)
        return {"ok": True, "views": 50, "reactions": 0, "fetched_at": now.isoformat()}

    monkeypatch.setattr(pipeline.insights, "fetch_post_stats", fake_stats)
    monkeypatch.setattr(pipeline, "_channel_handle", lambda config: "GitHub_Open_Source")
    monkeypatch.setattr(pipeline, "mark_daily", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "platform_stats", pipeline.platform_stats)
    def fake_collect(config, store, now=None):
        store.data.setdefault("external_stats", []).append({"devto": {"ok": True}})
        return {"devto": {"ok": True}}

    monkeypatch.setattr(pipeline.platform_stats, "collect", fake_collect)
    result = pipeline.metrics_command(object(), store, now=now, marker="metrics")
    assert result["ok"] is True
    assert store.data["news_topics"][0]["views"] == 50
    assert store.data["external_stats"][-1]["devto"]["ok"] is True


def test_external_stats_failure_does_not_fail_the_snapshot(monkeypatch):
    now = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)
    store = FakeStore({"news_topics": [], "published": {}})
    monkeypatch.setattr(pipeline, "_channel_handle", lambda config: "GitHub_Open_Source")
    monkeypatch.setattr(pipeline, "mark_daily", lambda *a, **k: None)

    def boom(config, store, now=None):
        raise RuntimeError("dev.to down")

    monkeypatch.setattr(pipeline.platform_stats, "collect", boom)
    result = pipeline.metrics_command(object(), store, now=now, marker="metrics")
    assert result["ok"] is True
    names = [name for name, _ in store.data["events"]]
    assert "external_stats_failed" in names
