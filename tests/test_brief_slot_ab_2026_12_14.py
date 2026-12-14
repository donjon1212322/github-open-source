"""Owner 14.12: A/B on the AI Brief's chair, 21:48Z -> 12:48Z for two weeks.

Why: by 21:48Z the brief is the day's fourth post and collects what the earlier
three left (146 views against 175 for the 01:13Z chair), and its own numbers
fell from 176 to 133. The A/B puts it in front of the US morning chair with a
clean 2 h 25 min gap.

The switch has to be a repository variable, not a deploy, and it must be one
rule for every clock: the GitHub crons (both registered), the Cloudflare
worker (both minutes in its table), the watchdog (its deadline moves) and a
manual dispatch (the guard sits inside the command).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ghos_v6 import cli, pipeline, watchdog
from ghos_v6.state import StateStore

REPO = Path(__file__).resolve().parents[1]


def _at(hour: int, minute: int = 48) -> datetime:
    return datetime(2026, 12, 15, hour, minute, tzinfo=timezone.utc)


@pytest.fixture()
def noon(monkeypatch):
    """Freeze the pipeline clock at 12:50Z: the guard must not depend on when CI runs."""
    frozen = type(
        "FrozenDatetime",
        (datetime,),
        {"now": classmethod(lambda cls, tz=None: _at(12, 50))},
    )
    monkeypatch.setattr(pipeline, "datetime", frozen)
    return frozen


@pytest.fixture()
def store(tmp_path):
    return StateStore(tmp_path)


class _Config:
    def __init__(self) -> None:
        self.telegram_bot_token = "x"
        self.telegram_test_channel_id = 1
        self.feature_ai_brief = True

    def require(self, *_names):
        return None

    def __getattr__(self, _name):
        return ""


def test_the_late_chair_is_the_default(monkeypatch):
    monkeypatch.delenv("BRIEF_EARLY_SLOT", raising=False)
    assert pipeline.brief_early_slot() is False
    assert pipeline.brief_slot_hour() == 21
    assert pipeline._news_slot_open(_at(12)) is False, "12:48 must not publish in late mode"
    assert pipeline._news_slot_open(_at(21)) is True


def test_the_switch_moves_the_chair_to_noon(monkeypatch):
    monkeypatch.setenv("BRIEF_EARLY_SLOT", "true")
    assert pipeline.brief_early_slot() is True
    assert pipeline.brief_slot_hour() == 12
    assert pipeline._news_slot_open(_at(12)) is True
    assert pipeline._news_slot_open(_at(2, 11)) is False, "the 10.11 barrier still holds"


@pytest.mark.parametrize("value", ["true", "1", "yes", "on", " TRUE "])
def test_every_spelling_of_on_moves_the_chair(monkeypatch, value):
    monkeypatch.setenv("BRIEF_EARLY_SLOT", value)
    assert pipeline.brief_slot_hour() == 12


@pytest.mark.parametrize("value", ["false", "0", "no", "off", ""])
def test_every_spelling_of_off_keeps_the_evening_chair(monkeypatch, value):
    monkeypatch.setenv("BRIEF_EARLY_SLOT", value)
    assert pipeline.brief_slot_hour() == 21


def test_both_crons_are_registered_and_the_guard_decides(noon, monkeypatch, tmp_path):
    """A stale queued dispatch or a late cron must never publish off-slot."""
    calls: list[str] = []
    monkeypatch.setattr(cli, "news_command", lambda *a, **k: calls.append("news") or {"ok": True, "published": True})
    monkeypatch.setattr(cli, "_record_news_outcome", lambda config, store, result: result)

    monkeypatch.delenv("BRIEF_EARLY_SLOT", raising=False)
    result = cli._run_scheduled(_Config(), store, "48 12 * * *", enforce_window=False)
    assert result["reason"] == "news_before_scheduled_slot"
    assert calls == [], "the noon cron is refused while the brief lives at 21:48"

    monkeypatch.setenv("BRIEF_EARLY_SLOT", "true")
    result = cli._run_scheduled(_Config(), StateStore(tmp_path / "early"), "48 12 * * *",
                                enforce_window=False)
    assert calls == ["news"]
    assert result["ok"] is True


def test_the_evening_cron_is_a_no_op_once_the_brief_is_out(noon, monkeypatch, tmp_path):
    """In early mode the 21:48 cron still fires; it must not post a second brief."""
    monkeypatch.setenv("BRIEF_EARLY_SLOT", "true")
    store = StateStore(tmp_path)
    store.data["news_topics"] = [{"published_at": "2026-12-15T12:50:00+00:00", "key": "k"}]
    # The real command: today's marker makes it a no-op before any token is read.
    monkeypatch.setattr(cli, "news_command", pipeline.news_command)
    result = cli._run_scheduled(_Config(), store, "48 21 * * *", enforce_window=False)
    assert result["reason"] == "news_already_published"
    assert store.data["last_runs"]["news"]["reason"] == "already_published"


def test_the_watchdog_deadline_follows_the_chair(monkeypatch):
    import importlib

    monkeypatch.delenv("BRIEF_EARLY_SLOT", raising=False)
    importlib.reload(watchdog)
    assert {slot[0]: slot[1] for slot in watchdog.SLOTS}["news"] == (22, 0)

    monkeypatch.setenv("BRIEF_EARLY_SLOT", "true")
    importlib.reload(watchdog)
    assert {slot[0]: slot[1] for slot in watchdog.SLOTS}["news"] == (12, 55)

    monkeypatch.delenv("BRIEF_EARLY_SLOT", raising=False)
    importlib.reload(watchdog)


def test_the_worker_table_carries_both_minutes():
    src = (REPO / "tools" / "external_tick" / "worker.js").read_text(encoding="utf-8")
    assert '["12:48", { command: "news" }]' in src
    assert '["21:48", { command: "news" }]' in src


def test_the_switch_reaches_a_runner():
    """The 14.12 finding: a variable no workflow passes cannot roll back a slot."""
    for name in ("pipeline.yml", "doctor.yml"):
        text = (REPO / ".github" / "workflows" / name).read_text(encoding="utf-8")
        assert re.search(r"^\s+BRIEF_EARLY_SLOT:\s*\$\{\{\s*vars\.BRIEF_EARLY_SLOT\s*\}\}$",
                         text, re.M), name


def test_the_env_example_documents_the_switch():
    text = (REPO / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^BRIEF_EARLY_SLOT=false$", text, re.M)
