"""Owner 14.12: the third chair is back, and the switch now actually works.

The 04.12 experiment ran two project posts a day for two weeks. The December
numbers closed it: the channel fell to 3.4 posts a day against 3.9 in November,
and the October-November frequency table prices the fourth post at +109 views a
day (3 posts -> 658, 4 -> 767), while the missing chair cost roughly 55 a day.
Reshaping the brief moved nothing, so reach sits in the count of posts.

The second finding of this change is a wiring bug: MIDDAY_POST_ENABLED was read
by the code but never passed by any workflow, so the advertised rollback
(`MIDDAY_POST_ENABLED=true`) could not reach a runner. Both directions are
covered here: default on, explicit off.
"""
from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest

from ghos_v6 import cli, pipeline, watchdog
from ghos_v6.state import StateStore

REPO = Path(__file__).resolve().parents[1]


class StrictConfig:
    def require(self, name: str) -> None:
        raise AssertionError(f"asked for {name}")


class FakeStore:
    def __init__(self) -> None:
        self.data: dict = {}
        self.events: list[tuple[str, dict]] = []
        self.saved = 0

    def event(self, name: str, **payload) -> None:
        self.events.append((name, payload))

    def save(self) -> None:
        self.saved += 1


def test_the_third_chair_is_on_when_nobody_says_anything(monkeypatch):
    monkeypatch.delenv("MIDDAY_POST_ENABLED", raising=False)
    assert pipeline.midday_post_enabled() is True
    assert cli._midday_post_enabled() is True
    assert watchdog._midday_post_enabled() is True


@pytest.mark.parametrize("value", ["false", "FALSE", "0", "no", "off", " off "])
def test_every_spelling_of_off_retires_the_chair(monkeypatch, value):
    monkeypatch.setenv("MIDDAY_POST_ENABLED", value)
    assert pipeline.midday_post_enabled() is False


@pytest.mark.parametrize("value", ["true", "1", "yes", "on", ""])
def test_every_spelling_of_on_keeps_it(monkeypatch, value):
    monkeypatch.setenv("MIDDAY_POST_ENABLED", value)
    assert pipeline.midday_post_enabled() is True


def test_publish_slot_publishes_the_third_post_without_any_variable(monkeypatch):
    monkeypatch.delenv("MIDDAY_POST_ENABLED", raising=False)
    with pytest.raises(AssertionError):
        # Reaches the token requirement: the chair was not refused.
        pipeline.publish_slot(StrictConfig(), FakeStore(), "us_midday")


def test_the_off_switch_still_refuses_and_records_why(monkeypatch):
    monkeypatch.setenv("MIDDAY_POST_ENABLED", "false")
    store = FakeStore()
    result = pipeline.publish_slot(StrictConfig(), store, "us_midday")
    assert result["reason"] == "midday_chair_disabled"
    assert store.events[0][1]["reason"] == "midday_chair_disabled"
    assert store.data["last_runs"]["publish:us_midday"]["reason"] == "midday_chair_disabled"


def test_sunday_still_belongs_to_the_digest_even_with_the_chair_on(monkeypatch, tmp_path):
    monkeypatch.delenv("MIDDAY_POST_ENABLED", raising=False)
    from datetime import datetime, timezone

    frozen = type(
        "FrozenDatetime",
        (datetime,),
        {"now": classmethod(
            lambda cls, tz=None: datetime(2026, 12, 13, 18, 13, tzinfo=timezone.utc))},
    )
    monkeypatch.setattr(pipeline, "datetime", frozen)
    config = pipeline.Config(telegram_bot_token="x", telegram_test_channel_id=123)
    result = pipeline.publish_slot(config, StateStore(tmp_path), "us_midday")
    assert result["reason"] == "sunday_digest_slot"


def test_the_watchdog_hunts_the_midday_chair_again(monkeypatch):
    monkeypatch.delenv("MIDDAY_POST_ENABLED", raising=False)
    importlib.reload(watchdog)
    assert "publish:us_midday" in {slot[0] for slot in watchdog.SLOTS}
    deadline = {slot[0]: slot[1] for slot in watchdog.SLOTS}["publish:us_midday"]
    assert deadline == (18, 30), "the chair keeps its 18:30Z deadline"


def test_every_workflow_that_runs_the_pipeline_passes_the_switch():
    """The rollback was documented for two weeks and could never reach a runner."""
    for name in ("pipeline.yml", "doctor.yml"):
        text = (REPO / ".github" / "workflows" / name).read_text(encoding="utf-8")
        assert re.search(r"^\s+MIDDAY_POST_ENABLED:\s*\$\{\{\s*vars\.MIDDAY_POST_ENABLED\s*\}\}$",
                         text, re.M), name


def test_the_env_example_documents_the_default():
    text = (REPO / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^MIDDAY_POST_ENABLED=true$", text, re.M)
