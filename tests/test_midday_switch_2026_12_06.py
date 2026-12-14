"""Owner 06.12: "постов как было 3 в день, так и осталось" - and it was true.

The two-post experiment was gated in the cron route only. Production is also
driven by ``tools/external_tick/worker.js`` on Cloudflare, which dispatches
``publish`` with ``slot=us_midday`` at 18:13Z regardless of any cron route, so
the third post kept going out and the channel looked untouched. The rule now
lives in ``publish_slot`` itself, where every clock has to pass.
"""
from __future__ import annotations

import pytest

from ghos_v6 import cli, pipeline, watchdog


class FakeStore:
    def __init__(self) -> None:
        self.data: dict = {}
        self.saved = 0
        self.events: list[tuple[str, dict]] = []

    def event(self, name: str, **payload) -> None:
        self.events.append((name, payload))

    def save(self) -> None:
        self.saved += 1


class StrictConfig:
    """Any use of a real token would raise: the guard must fire before that."""

    def require(self, name: str) -> None:
        raise AssertionError(f"publish_slot asked for {name}: the chair was not refused")


def test_the_retired_chair_is_refused_whatever_clock_asked(monkeypatch):
    monkeypatch.setenv("MIDDAY_POST_ENABLED", "false")
    store = FakeStore()
    result = pipeline.publish_slot(StrictConfig(), store, "us_midday")
    assert result == {"ok": True, "published": False,
                      "reason": "midday_chair_disabled", "slot": "us_midday"}
    assert store.events == [("publish_skipped",
                             {"slot": "us_midday", "reason": "midday_chair_disabled"})]
    # An honest refusal, so the watchdog retires the chair instead of hunting it.
    assert store.data["last_runs"]["publish:us_midday"]["reason"] == "midday_chair_disabled"
    assert store.saved == 1


def test_the_other_two_chairs_are_untouched(monkeypatch):
    monkeypatch.setenv("MIDDAY_POST_ENABLED", "false")
    with pytest.raises(AssertionError):
        # Reaches the token check, i.e. it was not refused by the experiment.
        pipeline.publish_slot(StrictConfig(), FakeStore(), "us_morning")


def test_the_chair_publishes_unless_it_is_switched_off(monkeypatch):
    """Owner 14.12: the two-post experiment is closed, the third post is back."""
    monkeypatch.delenv("MIDDAY_POST_ENABLED", raising=False)
    with pytest.raises(AssertionError):
        pipeline.publish_slot(StrictConfig(), FakeStore(), "us_midday")
    monkeypatch.setenv("MIDDAY_POST_ENABLED", "true")
    with pytest.raises(AssertionError):
        pipeline.publish_slot(StrictConfig(), FakeStore(), "us_midday")


def test_all_four_clocks_read_one_switch(monkeypatch):
    monkeypatch.delenv("MIDDAY_POST_ENABLED", raising=False)
    assert pipeline.midday_post_enabled() is True
    assert cli._midday_post_enabled() is True
    assert watchdog._midday_post_enabled() is True
    for off in ("false", "0", "no", "off", "FALSE"):
        monkeypatch.setenv("MIDDAY_POST_ENABLED", off)
        assert pipeline.midday_post_enabled() is False, off
        assert cli._midday_post_enabled() is False, off
        assert watchdog._midday_post_enabled() is False, off
    monkeypatch.setenv("MIDDAY_POST_ENABLED", "1")
    assert pipeline.midday_post_enabled() is True


def test_the_external_clock_still_has_its_slot_for_the_rollback():
    """The worker keeps the 18:13 entry so rollback stays an env change.

    That is only safe because publish_slot refuses the slot now: removing the
    entry would have made the rollback a redeploy of the Cloudflare Worker.
    """
    import pathlib

    worker = (pathlib.Path(__file__).resolve().parents[1]
              / "tools" / "external_tick" / "worker.js").read_text(encoding="utf-8")
    assert '["18:13", { command: "publish", slot: "us_midday" }]' in worker
