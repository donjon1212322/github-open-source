"""Owner 04.12, approved changes: two posts a day, a searchable channel bio,
and Bluesky no longer holding two thirds of the archive.

Measured before the change: a post is seen by 3.6 % of subscribers (median 71
views on ~2000), 47 people disabled notifications for every 2 who enabled them,
and 58 of 90 posts never left Telegram for Bluesky because of a one-post-a-day
rule.
"""
from __future__ import annotations

from ghos_v6 import cli, pipeline, watchdog
from ghos_v6.state import StateStore


class _Config:
    telegram_bot_token = "token"
    telegram_chat_id = "@GitHub_Open_Source"
    feature_bluesky = True

    def require(self, _name):
        return None

    def __getattr__(self, _name):
        return ""


# --- A. два поста в день ----------------------------------------------------

def test_the_midday_chair_is_back_by_default(monkeypatch):
    """Owner 14.12 closed the experiment: two posts a day lost views."""
    monkeypatch.delenv("MIDDAY_POST_ENABLED", raising=False)
    import importlib

    importlib.reload(watchdog)
    assert "publish:us_midday" in {slot[0] for slot in watchdog.SLOTS}
    # the other chairs are untouched
    assert {"collect", "publish:us_evening", "publish:us_morning", "news"} <= {
        slot[0] for slot in watchdog.SLOTS
    }


def test_the_switch_still_retires_the_midday_chair(monkeypatch):
    monkeypatch.setenv("MIDDAY_POST_ENABLED", "false")
    import importlib

    importlib.reload(watchdog)
    assert "publish:us_midday" not in {slot[0] for slot in watchdog.SLOTS}
    monkeypatch.delenv("MIDDAY_POST_ENABLED", raising=False)
    importlib.reload(watchdog)


def test_a_weekday_midday_run_publishes_nothing_when_switched_off(monkeypatch, tmp_path):
    monkeypatch.setenv("MIDDAY_POST_ENABLED", "false")
    called: list[str] = []
    monkeypatch.setattr(cli, "publish_slot", lambda *a, **k: called.append("publish") or {"ok": True})
    monkeypatch.setattr(cli, "collect_command", lambda *a, **k: {"ok": True})
    store = StateStore(tmp_path)
    from datetime import datetime, timezone

    wednesday = datetime(2026, 12, 2, 18, 13, tzinfo=timezone.utc)  # Wednesday
    result = cli._run_scheduled(_Config(), store, "13 18 * * *", now=wednesday, enforce_window=False)
    assert result.get("reason") == "midday_chair_disabled"
    assert called == []


def test_a_weekday_midday_run_publishes_the_third_post_by_default(monkeypatch, tmp_path):
    monkeypatch.delenv("MIDDAY_POST_ENABLED", raising=False)
    called: list[str] = []
    monkeypatch.setattr(cli, "publish_slot", lambda *a, **k: called.append(k.get("slot", a[2] if len(a) > 2 else "")) or {"ok": True})
    store = StateStore(tmp_path)
    from datetime import datetime, timezone

    wednesday = datetime(2026, 12, 2, 18, 13, tzinfo=timezone.utc)
    cli._run_scheduled(_Config(), store, "13 18 * * *", now=wednesday, enforce_window=False)
    assert called == ["us_midday"]


def test_sunday_midday_still_belongs_to_the_digest(monkeypatch, tmp_path):
    called: list[str] = []
    monkeypatch.setattr(cli, "digest_command", lambda *a, **k: called.append("digest") or {"ok": True})
    store = StateStore(tmp_path)
    from datetime import datetime, timezone

    sunday = datetime(2026, 12, 6, 18, 13, tzinfo=timezone.utc)
    cli._run_scheduled(_Config(), store, "13 18 * * *", now=sunday, enforce_window=False)
    assert called == ["digest"]


# --- B. описание канала -----------------------------------------------------

def test_the_channel_bio_fits_the_telegram_limit_and_carries_the_keywords():
    text = " ".join(pipeline.CHANNEL_DESCRIPTION.split())
    assert len(text) <= 255, len(text)
    low = text.lower()
    for keyword in ("open-source", "github", "self-hosted", "ai", "cli", "developer"):
        assert keyword in low, keyword


def test_the_bio_is_applied_and_a_no_op_run_says_so(tmp_path):
    calls: list[tuple[str, dict]] = []

    class _Telegram:
        def __init__(self, *_a, **_k):
            pass

        def api(self, method, payload=None):
            calls.append((method, payload or {}))
            if method == "getChat":
                return {"description": "old bio"}
            return True

    original = pipeline.TelegramClient
    pipeline.TelegramClient = _Telegram  # type: ignore[assignment]
    try:
        store = StateStore(tmp_path)
        result = pipeline.channel_description_command(_Config(), store)
        assert result["ok"] is True and result["changed"] is True
        assert calls[-1][0] == "setChatDescription"
        assert len(calls[-1][1]["description"]) <= 255
        assert "open-source" in calls[-1][1]["description"].lower()

        class _Already(_Telegram):
            def api(self, method, payload=None):
                if method == "getChat":
                    return {"description": result["description"]}
                return True

        pipeline.TelegramClient = _Already  # type: ignore[assignment]
        again = pipeline.channel_description_command(_Config(), store)
        assert again["changed"] is False and again["reason"] == "already_current"
    finally:
        pipeline.TelegramClient = original  # type: ignore[assignment]


def test_a_bio_over_the_limit_is_refused_before_it_reaches_telegram(tmp_path):
    class _Telegram:
        def __init__(self, *_a, **_k):
            raise AssertionError("Telegram must not be called")

    original = pipeline.TelegramClient
    pipeline.TelegramClient = _Telegram  # type: ignore[assignment]
    try:
        result = pipeline.channel_description_command(_Config(), StateStore(tmp_path), "x" * 256)
        assert result["ok"] is False and result["reason"] == "too_long"
    finally:
        pipeline.TelegramClient = original  # type: ignore[assignment]


# --- C. Bluesky: не один пост в день ---------------------------------------

def test_the_crosspost_cap_is_three_by_default(monkeypatch):
    monkeypatch.delenv("CROSSPOST_PER_DAY", raising=False)
    assert pipeline._crosspost_daily_cap() == 3


def test_the_crosspost_cap_can_be_dialled_down_and_is_bounded(monkeypatch):
    monkeypatch.setenv("CROSSPOST_PER_DAY", "1")
    assert pipeline._crosspost_daily_cap() == 1
    monkeypatch.setenv("CROSSPOST_PER_DAY", "999")
    assert pipeline._crosspost_daily_cap() == 10
    monkeypatch.setenv("CROSSPOST_PER_DAY", "не число")
    assert pipeline._crosspost_daily_cap() == 3


def test_all_three_posts_of_the_day_can_leave_for_bluesky(monkeypatch, tmp_path):
    """The one-a-day rule left 58 of 90 posts in ``held``."""
    from datetime import datetime, timezone

    monkeypatch.delenv("CROSSPOST_PER_DAY", raising=False)
    store = StateStore(tmp_path)
    now = datetime.now(timezone.utc)
    store.data["published"] = {}
    for index, (slot, score) in enumerate((("us_evening", 9.0), ("us_morning", 8.0), ("us_midday", 7.0))):
        key = f"owner/repo{index}"
        store.data["published"][key] = {
            "published_at": now.isoformat(),
            "score": score,
            "slot": slot,
            "crossposts": {"bluesky": {"status": "pending", "due_at": "2020-01-01T00:00:00+00:00"}},
        }
    published: list[str] = []

    class _Bluesky:
        def __init__(self, *_a, **_k):
            pass

        def post(self, *_a, **_k):
            published.append("x")
            return {"url": "https://bsky.app/x"}

    monkeypatch.setattr(pipeline, "BlueskyClient", _Bluesky)
    monkeypatch.setattr(pipeline, "build_crosspost_text", lambda *a, **k: "text")
    monkeypatch.setattr(pipeline, "_download_record_image", lambda *a, **k: (b"", ""))
    result = pipeline.process_crossposts(_Config(), store)
    assert result["published"] == 3, result
    assert len(published) == 3
