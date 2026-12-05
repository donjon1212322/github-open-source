"""Owner 04.12, items B and C: measure outside Telegram and inside the Brief.

B - dev.to and Bluesky were published to for weeks with no feedback loop.
C - the AI Brief is the fourth post of the day and had no views@24h at all.
Both are *measurements*: publishing behaviour must not change.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from ghos_v6 import platform_stats


class FakeStore:
    def __init__(self, data: dict | None = None) -> None:
        self.data = data or {}
        self.events: list[tuple[str, dict]] = []

    def event(self, name: str, **payload) -> None:
        self.events.append((name, payload))


class FakeResponse:
    def __init__(self, status_code: int, payload) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeDevTo:
    """Paginated like the real endpoint: a full page means "ask again"."""

    configured = True

    def __init__(self, articles) -> None:
        self.articles = articles
        self.pages: list[int] = []

    def published_articles(self, *, per_page: int = 100, page: int = 1):
        self.pages.append(page)
        start = (page - 1) * per_page
        return self.articles[start:start + per_page]


class BrokenDevTo:
    configured = True

    def published_articles(self, *, per_page: int = 100, page: int = 1):
        raise RuntimeError("boom github_pat_" + "A" * 20)


class FakeBluesky:
    """Answers per requested URI, so a wrongly included post changes the sums."""

    configured = True

    def __init__(self, counters: dict[str, dict], followers=31) -> None:
        self.counters = counters
        self.followers = followers

    def profile(self):
        return {"followersCount": self.followers}

    def metrics(self, urls):
        return {"posts": [self.counters[rkey.rsplit("/", 1)[-1]] for rkey in urls
                          if rkey.rsplit("/", 1)[-1] in self.counters],
                "failed_batches": 0}


class Unconfigured:
    configured = False


def published_record(url: str, status: str = "published") -> dict:
    return {"crossposts": {"bluesky": {"status": status, "url": url}}}


NOW = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)


def article(days_ago: int = 1, views=120, reactions=7, comments=2) -> dict:
    stamp = (NOW - timedelta(days=days_ago)).date().isoformat()
    return {"published_at": f"{stamp}T10:00:00Z", "page_views_count": views,
            "public_reactions_count": reactions, "comments_count": comments}


def test_devto_counts_views_reactions_and_comments_in_the_window():
    stats = platform_stats.devto_stats(FakeDevTo([
        article(1, 120, 7, 2),
        article(3, 30, 1, 0),
    ]), now=NOW)
    assert stats["ok"] is True
    assert stats["articles"] == 2
    assert stats["views"] == 150
    assert stats["views_per_article"] == 75.0
    assert stats["views_available"] is True
    assert stats["reactions"] == 8
    assert stats["comments"] == 2


def test_devto_describes_a_month_not_a_two_year_archive():
    """Owner 04.12: whether the surface brings traffic *now* is the question.

    The account holds hundreds of articles. A lifetime total says nothing
    about this month, so the stats describe a 30-day window.
    """
    stats = platform_stats.devto_stats(FakeDevTo([
        article(2, 100, 5, 1),
        article(40, 900, 40, 9),   # outside the window: ignored on purpose
        article(400, 5000, 90, 30),
    ]), now=NOW)
    assert stats["articles"] == 1
    assert stats["views"] == 100
    assert stats["reactions"] == 5
    assert stats["window_days"] == 30


def test_devto_reads_every_page_not_just_the_first_hundred():
    """Owner 04.12: the first live run reported exactly 100 articles - a page.

    The counts must cover the whole archive, otherwise every total silently
    undercounts as the channel grows.
    """
    client = FakeDevTo([article(1) for _ in range(250)])
    stats = platform_stats.devto_stats(client, per_page=100, now=NOW)
    assert stats["articles"] == 250
    assert stats["views"] == 250 * 120
    # 250 rows = two full pages and a partial one, so the archive is read out
    assert client.pages == [1, 2, 3]
    assert stats["complete"] is True


def test_devto_stops_paging_at_the_cap():
    client = FakeDevTo([article(1) for _ in range(1000)])
    stats = platform_stats.devto_stats(client, per_page=100, pages=2, now=NOW)
    assert stats["articles"] == 200
    assert client.pages == [1, 2]
    # The cap ran out first: the report must call these numbers a floor.
    assert stats["complete"] is False


def test_devto_stops_paging_once_a_page_reaches_past_the_window():
    """Newest first: no need to walk 500 articles to describe a month."""
    client = FakeDevTo([article(1) for _ in range(100)]
                       + [article(45) for _ in range(100)])
    stats = platform_stats.devto_stats(client, per_page=100, now=NOW)
    assert client.pages == [1, 2]
    assert stats["articles"] == 100
    assert stats["complete"] is True


def test_devto_without_page_views_says_so_instead_of_zero():
    """Owner 04.12: an unexposed counter is not zero views."""
    stats = platform_stats.devto_stats(FakeDevTo([
        {"published_at": NOW.date().isoformat() + "T09:00:00Z",
         "public_reactions_count": 3, "comments_count": 1},
    ]), now=NOW)
    assert stats["ok"] is True
    assert stats["views"] == 0
    assert stats["views_available"] is False


def test_devto_failure_does_not_break_the_report():
    stats = platform_stats.devto_stats(BrokenDevTo())
    assert stats["ok"] is False
    assert "boom" in stats["reason"]
    # sanitize() scrubs credential-shaped text before it can reach the report
    assert "github_pat_AAAA" not in stats["reason"]


def test_unconfigured_platform_is_reported_not_invented():
    assert platform_stats.devto_stats(Unconfigured())["reason"] == "not_configured"
    assert platform_stats.bluesky_stats(Unconfigured(), [])["reason"] == "not_configured"


def test_bluesky_sums_counters_for_published_posts_only():
    records = [
        published_record("https://bsky.app/profile/x/post/1"),
        published_record("https://bsky.app/profile/x/post/2"),
        published_record("https://bsky.app/profile/x/post/3", status="held"),
    ]
    stats = platform_stats.bluesky_stats(
        FakeBluesky({
            "1": {"likeCount": 4, "repostCount": 1, "replyCount": 2},
            "2": {"likeCount": 3, "repostCount": 0, "replyCount": 1},
            # A held post's counters must never reach the report: it was
            # written but never published, so its numbers are not ours.
            "3": {"likeCount": 99, "repostCount": 99, "replyCount": 99},
        }),
        records,
    )
    assert stats["ok"] is True
    assert stats["posts"] == 2
    assert stats["likes"] == 7
    assert stats["reposts"] == 1
    assert stats["replies"] == 3
    assert stats["followers"] == 31


def test_bluesky_has_no_view_metric():
    """Bluesky exposes no post views; the module must not pretend otherwise."""
    stats = platform_stats.bluesky_stats(FakeBluesky({}), [])
    assert "views" not in stats


def test_sample_is_replaced_within_one_day_not_duplicated():
    store = FakeStore()
    day = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)
    platform_stats.record_sample(store, {"devto": {"articles": 1}}, now=day)
    platform_stats.record_sample(store, {"devto": {"articles": 2}}, now=day)
    history = store.data["external_stats"]
    assert len(history) == 1
    assert history[0]["devto"]["articles"] == 2


def test_report_shows_week_over_week_delta():
    now = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)
    store = FakeStore({"external_stats": [
        {"date": "2026-11-27", "version": platform_stats.SAMPLE_VERSION,
         "devto": {"ok": True, "articles": 30, "views": 0, "views_available": False,
                   "reactions": 10, "comments": 1},
         "bluesky": {"ok": True, "posts": 28, "likes": 5, "reposts": 0,
                     "replies": 1, "followers": 40}},
        {"date": "2026-12-04", "version": platform_stats.SAMPLE_VERSION,
         "devto": {"ok": True, "articles": 32, "views": 0, "views_available": False,
                   "reactions": 16, "comments": 1},
         "bluesky": {"ok": True, "posts": 31, "likes": 9, "reposts": 2,
                     "replies": 1, "followers": 44}},
    ]})
    text = "\n".join(platform_stats.report_lines(store, now=now))
    assert "dev.to (30d)" in text and "32" in text
    assert "views not exposed" in text
    assert "reactions +6" in text
    # Owner 05.12: the baseline date is named, not implied to be exactly 7 d.
    assert "vs 27.11 (7d ago)" in text
    assert "followers +4" in text
    # Owner 04.12: no "1 replies" in a report a person reads.
    assert "1 comment" in text
    assert "1 comments" not in text
    assert "likes +4" in text


def test_the_week_delta_uses_the_older_sample_not_yesterdays():
    """Owner 04.12: a delta against yesterday would call steady growth a spike.

    Yesterday's sample sits 1 day back, so the 7-day comparison must reach past
    it to the 2026-11-27 sample instead of taking the newest one.
    """
    now = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)
    store = FakeStore({"external_stats": [
        {"date": "2026-11-27", "version": platform_stats.SAMPLE_VERSION,
         "devto": {"ok": True, "articles": 10, "views": 0, "views_available": False,
                   "reactions": 50, "comments": 0},
         "bluesky": {"ok": True, "posts": 5, "likes": 100, "reposts": 0,
                     "replies": 0, "followers": 10}},
        {"date": "2026-12-03", "version": platform_stats.SAMPLE_VERSION,
         "devto": {"ok": True, "articles": 31, "views": 0, "views_available": False,
                   "reactions": 15, "comments": 0},
         "bluesky": {"ok": True, "posts": 30, "likes": 8, "reposts": 0,
                     "replies": 0, "followers": 43}},
        {"date": "2026-12-04", "version": platform_stats.SAMPLE_VERSION,
         "devto": {"ok": True, "articles": 32, "views": 0, "views_available": False,
                   "reactions": 17, "comments": 0},
         "bluesky": {"ok": True, "posts": 31, "likes": 9, "reposts": 0,
                     "replies": 0, "followers": 44}},
    ]})
    previous = platform_stats._previous(store, 7, now=now)
    assert previous["date"] == "2026-11-27"
    text = "\n".join(platform_stats.report_lines(store, now=now))
    assert "reactions -33" in text  # 17 now vs 50 a week ago
    assert "followers +34" in text


def test_a_sample_from_older_measuring_code_is_not_used_as_a_baseline():
    """Owner 05.12: the 04.12 Bluesky read was truncated, so it is not a baseline."""
    now = datetime(2026, 12, 11, 20, 0, tzinfo=timezone.utc)
    store = FakeStore({"external_stats": [
        {"date": "2026-12-04",  # no "version": the truncated read
         "devto": {"ok": True, "articles": 55, "views": 1967, "views_available": True,
                   "views_per_article": 35.8, "reactions": 13, "comments": 2,
                   "complete": True, "window_days": 30},
         "bluesky": {"ok": True, "posts": 25, "likes": 38, "reposts": 0,
                     "replies": 1, "followers": 6, "missing": 8}},
        {"date": "2026-12-11", "version": platform_stats.SAMPLE_VERSION,
         "devto": {"ok": True, "articles": 55, "views": 2400, "views_available": True,
                   "views_per_article": 43.6, "reactions": 18, "comments": 3,
                   "complete": True, "window_days": 30},
         "bluesky": {"ok": True, "posts": 33, "likes": 51, "reposts": 1,
                     "replies": 3, "followers": 6, "missing": 0}},
    ]})
    assert platform_stats._previous(store, 7, now=now) == {}
    text = "\n".join(platform_stats.report_lines(store, now=now))
    assert "reactions +" not in text and "likes +" not in text


def test_a_half_read_month_is_labelled_as_a_floor():
    """Owner 04.12: the page cap stopped the read, so the totals are a floor."""
    now = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)
    base = {"ok": True, "window_days": 30, "articles": 55, "views": 2400,
            "views_per_article": 43.6, "views_available": True,
            "reactions": 12, "comments": 1}

    def line(complete: bool) -> str:
        store = FakeStore({"external_stats": [
            {"date": "2026-12-04", "devto": {**base, "complete": complete},
             "bluesky": {"ok": False, "reason": "not_configured"}}]})
        return "\n".join(platform_stats.report_lines(store, now=now))

    assert "lower bound: page cap reached" in line(False)
    assert "lower bound" not in line(True)


def test_a_single_recent_sample_gives_no_week_delta():
    """Owner 04.12: comparing with yesterday is not a weekly comparison."""
    now = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)
    sample = {"devto": {"ok": True, "articles": 32, "views": 0, "views_available": False,
                        "reactions": 17, "comments": 1},
              "bluesky": {"ok": True, "posts": 31, "likes": 9, "reposts": 2,
                          "replies": 1, "followers": 44}}
    store = FakeStore({"external_stats": [{"date": "2026-12-03", **sample},
                                          {"date": "2026-12-04", **sample}]})
    assert platform_stats._previous(store, 7, now=now) == {}
    text = "\n".join(platform_stats.report_lines(store, now=now))
    assert "reactions +" not in text and "reactions -" not in text
    assert "followers +" not in text


def test_no_samples_means_no_block():
    assert platform_stats.report_lines(FakeStore()) == []


def test_collect_never_raises_and_records_a_sample(monkeypatch):
    class Config:
        dev_api_key = "k"
        bluesky_handle = "h"
        bluesky_app_password = "p"

    monkeypatch.setattr(platform_stats, "devto_stats", lambda client: {"ok": True, "articles": 1})
    monkeypatch.setattr(platform_stats, "bluesky_stats", lambda client, records: {"ok": True, "posts": 1})
    store = FakeStore()
    sample = platform_stats.collect(Config(), store)
    assert sample["devto"]["articles"] == 1
    assert store.data["external_stats"][0]["bluesky"]["posts"] == 1
    assert store.events[0][0] == "external_stats_collected"


def test_devto_published_articles_requests_the_me_endpoint(monkeypatch):
    from ghos_v6 import platforms

    calls = {}

    def fake_request(self, method, url, params=None, **kwargs):
        calls.update({"method": method, "url": url, "params": params or {}})
        return FakeResponse(200, [{"id": 1, "public_reactions_count": 2}])

    monkeypatch.setattr(platforms.DevToClient, "_request", fake_request)
    rows = platforms.DevToClient("key").published_articles(per_page=9999, page=2)
    assert calls["url"].endswith("/api/articles/me/published")
    assert calls["method"] == "GET"
    assert calls["params"] == {"per_page": 1000, "page": 2}
    assert rows == [{"id": 1, "public_reactions_count": 2}]


def test_bluesky_metrics_build_at_uris_from_permalinks(monkeypatch):
    from ghos_v6 import platforms

    seen = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        seen["uris"] = params["uris"]
        return FakeResponse(200, {"posts": [{"likeCount": 1}]})

    monkeypatch.setattr(platforms.requests, "get", fake_get)
    client = platforms.BlueskyClient("handle", "pass")
    monkeypatch.setattr(client, "create_session",
                        lambda: {"did": "did:plc:abc", "accessJwt": "jwt"})
    result = client.metrics(["https://bsky.app/profile/handle/post/3kabc/"])
    assert seen["uris"] == ["at://did:plc:abc/app.bsky.feed.post/3kabc"]
    assert result == {"posts": [{"likeCount": 1}], "failed_batches": 0}


def test_bluesky_metrics_reads_every_batch_of_25(monkeypatch):
    """Owner 05.12: the first live run sent 33 links, measured 25 and called
    the other 8 "not found" - a truncation reported as a platform gap."""
    from ghos_v6 import platforms

    batches: list[list[str]] = []

    def fake_get(url, params=None, headers=None, timeout=None):
        batches.append(list(params["uris"]))
        return FakeResponse(200, {"posts": [{"likeCount": 1} for _ in params["uris"]]})

    monkeypatch.setattr(platforms.requests, "get", fake_get)
    client = platforms.BlueskyClient("handle", "pass")
    monkeypatch.setattr(client, "create_session",
                        lambda: {"did": "did:plc:abc", "accessJwt": "jwt"})
    urls = [f"https://bsky.app/profile/handle/post/{i}" for i in range(33)]
    result = client.metrics(urls)
    assert [len(b) for b in batches] == [25, 8]
    assert len(result["posts"]) == 33
    assert result["failed_batches"] == 0


def test_bluesky_keeps_the_batches_that_answered(monkeypatch):
    """A dead second batch must not erase the first one's numbers."""
    from ghos_v6 import platforms

    calls = {"n": 0}

    def fake_get(url, params=None, headers=None, timeout=None):
        calls["n"] += 1
        if calls["n"] == 2:
            return FakeResponse(502, {})
        return FakeResponse(200, {"posts": [{"likeCount": 2} for _ in params["uris"]]})

    monkeypatch.setattr(platforms.requests, "get", fake_get)
    client = platforms.BlueskyClient("handle", "pass")
    monkeypatch.setattr(client, "create_session",
                        lambda: {"did": "did:plc:abc", "accessJwt": "jwt"})
    urls = [f"https://bsky.app/profile/handle/post/{i}" for i in range(30)]
    result = client.metrics(urls)
    assert len(result["posts"]) == 25
    assert result["failed_batches"] == 1


def test_a_failed_batch_is_not_reported_as_a_deleted_post():
    records = [published_record(f"https://bsky.app/profile/x/post/{i}") for i in range(30)]

    class HalfBluesky(FakeBluesky):
        def metrics(self, urls):
            return {"posts": [{"likeCount": 1}], "failed_batches": 1}

    stats = platform_stats.bluesky_stats(HalfBluesky({}), records)
    assert stats["failed_batches"] == 1
    assert stats["missing"] == 0


def test_bluesky_metrics_failure_raises_for_the_caller_to_absorb(monkeypatch):
    from ghos_v6 import platforms

    monkeypatch.setattr(platforms.requests, "get",
                        lambda *a, **k: FakeResponse(500, {}))
    client = platforms.BlueskyClient("handle", "pass")
    monkeypatch.setattr(client, "create_session", lambda: {"did": "did:plc:abc", "accessJwt": "jwt"})
    with pytest.raises(platforms.PlatformError):
        client.metrics(["https://bsky.app/profile/handle/post/1"])
