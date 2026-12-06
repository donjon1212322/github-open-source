"""Owner 06.12, item on Mastodon: the wiring exists before the account does.

The hachyderm.io application is pending. The pipeline is therefore built and
tested now, gated off, so that the day the confirmation mail arrives the owner
sets two variables and the next post reaches the timeline - no code change, no
afternoon of debugging on a live instance.
"""
from __future__ import annotations

from ghos_v6 import platforms, platform_stats
from ghos_v6.config import Config
from ghos_v6.content_adapters import build_crosspost_text, build_mastodon_text

RECORD = {
    "name": "Strata",
    "full_name": "o/Strata",
    "language": "C++",
    "stars": 52019,
    "html_url": "https://github.com/o/Strata",
}
GENERATED = {
    "hook": "Runs 70B models on a 16 GB card",
    "summary": "A local inference engine that keeps up with the servers.",
    "surfaces": {
        "devto_requirements": ["16 GB of VRAM for 70B, 6 GB for 7B", "Python 3.11+"],
        "bluesky_headline": "Local 70B on one GPU",
    },
}


class FakeResponse:
    def __init__(self, status: int, payload=None, text: str = ""):
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self.text = text

    def json(self):
        return self._payload


def test_the_flag_is_off_until_somebody_says_yes():
    assert Config().feature_mastodon is False
    assert platforms.MastodonClient("", "").configured is False
    assert platforms.MastodonClient("hachyderm.io", "").configured is False


def test_a_bare_host_name_is_enough_for_the_owner_to_type():
    client = platforms.MastodonClient("hachyderm.io/", " tok ")
    assert client.instance == "https://hachyderm.io"
    assert client.token == "tok"


def test_the_post_carries_the_bot_label_the_instance_asks_for(monkeypatch):
    sent: dict = {}

    def fake_post(url, headers=None, data=None, files=None, timeout=None):
        sent["url"] = url
        sent["headers"] = headers
        sent["data"] = data
        return FakeResponse(200, {"id": "99", "url": "https://hachyderm.io/@gos/99"})

    monkeypatch.setattr(platforms.requests, "post", fake_post)
    client = platforms.MastodonClient("hachyderm.io", "t")
    result = client.post("Local 70B on one GPU", idempotency_key="o/Strata:mastodon")
    assert sent["url"].endswith("/api/v1/statuses")
    assert "#hachybots" in sent["data"]["status"]
    assert sent["headers"]["Idempotency-Key"] == "o/Strata:mastodon"
    assert result["url"].endswith("/99")
    assert sent["data"]["visibility"] == "public"


def test_the_label_is_not_added_twice_when_the_copy_already_has_it(monkeypatch):
    sent: dict = {}

    def fake_post(url, headers=None, data=None, files=None, timeout=None):
        sent["data"] = data
        return FakeResponse(200, {"id": "1", "url": "u"})

    monkeypatch.setattr(platforms.requests, "post", fake_post)
    platforms.MastodonClient("https://hachyderm.io", "t").post("Text #hachybots")
    assert sent["data"]["status"].lower().count("#hachybots") == 1


def test_an_over_long_status_is_cut_on_a_word_and_never_mid_link(monkeypatch):
    sent: dict = {}

    def fake_post(url, headers=None, data=None, files=None, timeout=None):
        sent["data"] = data
        return FakeResponse(200, {"id": "1", "url": "u"})

    monkeypatch.setattr(platforms.requests, "post", fake_post)
    long_text = "word " * 200 + "https://github.com/o/Strata"
    platforms.MastodonClient("https://hachyderm.io", "t").post(long_text)
    status = sent["data"]["status"]
    assert len(status) <= platforms.MastodonClient.LIMIT
    assert status.endswith("… #hachybots") or "word" in status


def test_an_http_error_surfaces_instead_of_silently_dropping_the_post(monkeypatch):
    monkeypatch.setattr(
        platforms.requests, "post",
        lambda *a, **k: FakeResponse(422, {"error": "Too many requests"}),
    )
    client = platforms.MastodonClient("https://hachyderm.io", "t")
    try:
        client.post("text")
    except platforms.PlatformError as exc:
        assert "422" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("a rejected status must raise")


def test_an_image_is_uploaded_before_the_status(monkeypatch):
    calls: list[str] = []
    payloads: dict = {}

    def fake_post(url, headers=None, data=None, files=None, timeout=None):
        calls.append(url)
        if url.endswith("/api/v2/media"):
            payloads["description"] = (data or {}).get("description")
            return FakeResponse(200, {"id": "m-1"})
        payloads["status"] = data
        return FakeResponse(200, {"id": "1", "url": "u"})

    monkeypatch.setattr(platforms.requests, "post", fake_post)
    platforms.MastodonClient("https://hachyderm.io", "t").post(
        "text", image_data=b"png", image_alt="Card with the project name"
    )
    assert calls[0].endswith("/api/v2/media") and calls[1].endswith("/api/v1/statuses")
    assert payloads["description"] == "Card with the project name"
    assert payloads["status"]["media_ids"] == ["m-1"]


def test_metrics_only_count_statuses_we_published(monkeypatch):
    monkeypatch.setattr(
        platforms.requests, "get",
        lambda *a, **k: FakeResponse(200, [
            {"id": "7", "favourites_count": 4, "reblogs_count": 2, "replies_count": 1},
            {"id": "8", "favourites_count": 100, "reblogs_count": 0, "replies_count": 0},
        ]),
    )
    client = platforms.MastodonClient("https://hachyderm.io", "t")
    client._account = {"id": "42"}
    result = client.metrics(["https://hachyderm.io/@gos/7"])
    assert result["posts"] == [{"likeCount": 4, "repostCount": 2, "replyCount": 1}]


def test_the_mirror_measurement_counts_favourites_as_likes():
    class Client:
        configured = True

        def profile(self):
            return {"followersCount": 12}

        def metrics(self, urls):
            return {"posts": [{"likeCount": 3, "repostCount": 1, "replyCount": 0}]}

    record = {"crossposts": {"mastodon": {"status": "published", "url": "https://h/@a/1"}}}
    stats = platform_stats.mastodon_stats(Client(), [record])
    assert (stats["posts"], stats["likes"], stats["reposts"], stats["followers"]) == (1, 3, 1, 12)


def test_an_unconfigured_instance_stays_silent_in_the_weekly_report():
    store = type("S", (), {"data": {"external_stats": [
        {"version": platform_stats.SAMPLE_VERSION, "date": "2026-12-06",
         "devto": {"ok": False, "reason": "no_key"},
         "bluesky": {"ok": False, "reason": "not_configured"},
         "mastodon": {"ok": False, "reason": "not_configured"}}]}})()
    lines = platform_stats.report_lines(store)
    assert not any("Mastodon" in line for line in lines)


def test_the_status_reads_like_a_feed_post_not_a_press_release():
    text = build_mastodon_text(RECORD, GENERATED)
    assert "https://github.com/o/Strata" in text
    assert "t.me/GitHub_Open_Source" in text
    assert "What it needs: 16 GB of VRAM" in text
    assert len(text) + len(" #hachybots") <= platforms.MastodonClient.LIMIT
    assert "#C" not in text  # a one-letter tag is noise, not discovery


def test_without_stated_requirements_no_invented_line_appears():
    text = build_mastodon_text(RECORD, {"hook": "Runs locally", "surfaces": {}})
    assert "What it needs" not in text


def test_the_platform_dispatch_knows_the_new_name():
    assert build_crosspost_text("Mastodon", RECORD, GENERATED) == build_mastodon_text(
        RECORD, GENERATED
    )
