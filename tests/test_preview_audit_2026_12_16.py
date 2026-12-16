"""Owner 16.12: "проверь почему карточки нет в посте".

Two live posts (3714 flectar/mail on 13.12, 3724 lewisorton/tailremote on 15.12)
went out with a real, reachable image and no picture in the post. Telegram
dropped the link preview; ``send_text`` retried once, then disabled the preview
and published quietly. Nothing in state or events said a word, so the defect
was found by the owner days later, by eye.

The fix does not guess at Telegram's reasons - nobody can. It looks at what the
reader sees: the public page either carries a preview block or it does not. If
it does not, the picture is re-hosted and the message is edited in place, which
is exactly what repaired 3714 and 3724 by hand.
"""
from __future__ import annotations

import pytest

from ghos_v6 import pipeline

WITH_PREVIEW = """
<div class="tgme_widget_message_wrap"><div class="tgme_widget_message" data-post="GitHub_Open_Source/3714">
<a class="tgme_widget_message_link_preview" href="https://i.ibb.co/x/img.jpg"></a>
<div class="tgme_widget_message_text">text</div></div></div>
"""
WITHOUT_PREVIEW = """
<div class="tgme_widget_message_wrap"><div class="tgme_widget_message" data-post="GitHub_Open_Source/3724">
<div class="tgme_widget_message_text">text</div></div></div>
"""
NOT_RENDERED = """
<div class="tgme_widget_message_wrap"><div class="tgme_widget_message" data-post="GitHub_Open_Source/3724">
</div></div>
"""


class _Response:
    def __init__(self, text: str, status: int = 200) -> None:
        self.text = text
        self.status_code = status


def _page(html: str, status: int = 200):
    def fake_get(url, **kwargs):  # noqa: ARG001
        return _Response(html, status)
    return fake_get


def test_a_post_with_a_preview_is_reported_present(monkeypatch):
    monkeypatch.setattr(pipeline.requests, "get", _page(WITH_PREVIEW))
    assert pipeline.public_preview_missing("https://t.me/GitHub_Open_Source/3714", 3714) is False


def test_a_post_without_any_picture_is_reported_missing(monkeypatch):
    monkeypatch.setattr(pipeline.requests, "get", _page(WITHOUT_PREVIEW))
    assert pipeline.public_preview_missing("https://t.me/GitHub_Open_Source/3724", 3724) is True


def test_an_unrendered_page_is_unknown_not_missing(monkeypatch):
    """A false "missing" would rewrite a post that is perfectly fine."""
    monkeypatch.setattr(pipeline.requests, "get", _page(NOT_RENDERED))
    assert pipeline.public_preview_missing("https://t.me/GitHub_Open_Source/3724", 3724) is None


def test_an_unavailable_page_is_unknown(monkeypatch):
    monkeypatch.setattr(pipeline.requests, "get", _page("", 502))
    assert pipeline.public_preview_missing("https://t.me/GitHub_Open_Source/3724", 3724) is None


def test_a_private_link_is_never_probed():
    assert pipeline.public_preview_missing("https://t.me/c/123456/3724", 3724) is None
    assert pipeline.public_preview_missing("", 0) is None


def test_the_check_is_off_unless_the_slot_asks_for_it(monkeypatch):
    monkeypatch.delenv("GHOS_LIVE_PREVIEW_AUDIT", raising=False)
    called: list[str] = []
    monkeypatch.setattr(
        pipeline, "public_preview_missing", lambda *a, **k: called.append("probe") or True
    )
    store = _Store()
    assert pipeline._audit_new_preview(None, store, {"telegram_link": "x"}, "a/b") == "not_checked"
    assert called == [] and store.events == []


class _Store:
    def __init__(self) -> None:
        self.data = {"published": {}}
        self.events: list[tuple] = []

    def event(self, name, **fields):
        self.events.append((name, fields))

    def save(self):
        pass


def test_a_missing_preview_is_healed_in_place_and_recorded(monkeypatch):
    monkeypatch.setenv("GHOS_LIVE_PREVIEW_AUDIT", "1")
    monkeypatch.setattr(pipeline, "public_preview_missing", lambda *a, **k: True)
    monkeypatch.setattr(pipeline.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        pipeline, "preview_fix_command", lambda *a, **k: {"ok": True, "repo": "a/b"}
    )
    store = _Store()
    record = {"telegram_message_id": 3724, "telegram_link": "https://t.me/x/3724"}
    assert pipeline._audit_new_preview(None, store, record, "lewisorton/tailremote") == "healed"
    assert [name for name, _ in store.events] == ["preview_missing", "preview_healed"]


def test_a_failed_heal_is_recorded_rather_than_hidden(monkeypatch):
    monkeypatch.setenv("GHOS_LIVE_PREVIEW_AUDIT", "1")
    monkeypatch.setattr(pipeline, "public_preview_missing", lambda *a, **k: True)
    monkeypatch.setattr(pipeline.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        pipeline, "preview_fix_command", lambda *a, **k: {"ok": False, "reason": "no_image_candidate"}
    )
    store = _Store()
    assert pipeline._audit_new_preview(None, store, {"telegram_message_id": 1}, "a/b") == "missing"
    assert store.events[-1][0] == "preview_heal_failed"
    assert store.events[-1][1]["reason"] == "no_image_candidate"


def test_an_unknown_state_is_recorded_as_unverified(monkeypatch):
    monkeypatch.setenv("GHOS_LIVE_PREVIEW_AUDIT", "1")
    monkeypatch.setattr(pipeline, "public_preview_missing", lambda *a, **k: None)
    monkeypatch.setattr(pipeline.time, "sleep", lambda _s: None)
    store = _Store()
    assert pipeline._audit_new_preview(None, store, {"telegram_message_id": 2}, "a/b") == "unverified"
    assert store.events[0][0] == "preview_unverified"


def test_a_good_post_is_left_alone(monkeypatch):
    monkeypatch.setenv("GHOS_LIVE_PREVIEW_AUDIT", "1")
    monkeypatch.setattr(pipeline, "public_preview_missing", lambda *a, **k: False)
    monkeypatch.setattr(pipeline.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        pipeline, "preview_fix_command",
        lambda *a, **k: pytest.fail("a healthy post must not be edited"),
    )
    store = _Store()
    assert pipeline._audit_new_preview(None, store, {"telegram_message_id": 3}, "a/b") == "present"
    assert store.events == []


def test_the_audit_command_sweeps_the_newest_posts(monkeypatch):
    """Manual sweep: 3714 and 3724 were found by eye two days later."""
    store = _Store()
    store.data["published"] = {
        "old/one": {"published_at": "2026-12-10T00:00:00", "telegram_message_id": 1,
                    "telegram_link": "https://t.me/x/1"},
        "flectar/mail": {"published_at": "2026-12-13T15:14:00", "telegram_message_id": 3714,
                         "telegram_link": "https://t.me/x/3714"},
        "lewisorton/tailremote": {"published_at": "2026-12-15T15:14:00",
                                  "telegram_message_id": 3724,
                                  "telegram_link": "https://t.me/x/3724"},
    }
    states = {"https://t.me/x/1": False, "https://t.me/x/3714": True, "https://t.me/x/3724": True}

    def fake_missing(link, _message_id):
        return states[link]

    monkeypatch.setattr(pipeline, "public_preview_missing", fake_missing)
    healed_repos: list[str] = []

    def fake_fix(_config, _store, repo=""):
        healed_repos.append(repo)
        return {"ok": True}

    monkeypatch.setattr(pipeline, "preview_fix_command", fake_fix)
    class _Config:
        def require(self, *_names):
            return None

    result = pipeline.preview_audit_command(_Config(), store, limit=3)
    assert result["checked"] == 3
    assert result["present"] == 1 and result["healed"] == 2
    assert sorted(healed_repos) == ["flectar/mail", "lewisorton/tailremote"]


def test_a_failing_repair_never_fails_the_publish(monkeypatch):
    """16.12 15:14: post 3728 was live and fine; the repair raised
    "message is not modified" and turned a successful publish into a red run."""
    monkeypatch.setenv("GHOS_LIVE_PREVIEW_AUDIT", "1")
    monkeypatch.setattr(pipeline, "public_preview_missing", lambda *a, **k: True)
    monkeypatch.setattr(pipeline.time, "sleep", lambda _s: None)

    def boom(*_a, **_k):
        raise RuntimeError("Telegram editMessageText failed: message is not modified")

    monkeypatch.setattr(pipeline, "preview_fix_command", boom)
    store = _Store()
    outcome = pipeline._audit_new_preview(None, store, {"telegram_message_id": 3728}, "a/b")
    assert outcome == "present", "the picture was there, the page lagged"
    assert [name for name, _ in store.events] == ["preview_missing", "preview_present_late"]


def test_any_other_repair_error_is_recorded_not_raised(monkeypatch):
    monkeypatch.setenv("GHOS_LIVE_PREVIEW_AUDIT", "1")
    monkeypatch.setattr(pipeline, "public_preview_missing", lambda *a, **k: True)
    monkeypatch.setattr(pipeline.time, "sleep", lambda _s: None)

    def boom(*_a, **_k):
        raise RuntimeError("imgbb said no")

    monkeypatch.setattr(pipeline, "preview_fix_command", boom)
    store = _Store()
    assert pipeline._audit_new_preview(None, store, {"telegram_message_id": 5}, "a/b") == "failed"
    assert store.events[-1][0] == "preview_heal_failed"


def test_the_check_waits_for_the_page_to_render(monkeypatch):
    """The immediate check was the bug: a fresh post has no preview block yet."""
    monkeypatch.setenv("GHOS_LIVE_PREVIEW_AUDIT", "1")
    monkeypatch.setattr(pipeline.time, "sleep", lambda _s: None)
    seen_after: list[str] = []

    def first_missing_then_present(link, _message_id):
        seen_after.append(link)
        # The page renders the preview on the second look.
        return None if len(seen_after) == 1 else False

    monkeypatch.setattr(pipeline, "public_preview_missing", first_missing_then_present)
    monkeypatch.setattr(
        pipeline, "preview_fix_command",
        lambda *a, **k: pytest.fail("nothing to repair"),
    )
    store = _Store()
    assert pipeline._audit_new_preview(None, store, {"telegram_message_id": 6}, "a/b") == "present"
    assert len(seen_after) == 2
