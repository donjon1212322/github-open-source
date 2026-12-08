"""The session helper must never print a usable secret by accident."""
from __future__ import annotations

import importlib.util
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "tools" / "tg_session.py"


def _module():
    spec = importlib.util.spec_from_file_location("tg_session_tool", TOOL)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_masked_session_keeps_only_its_edges():
    tool = _module()
    session = "1BVtsOK7u" + "x" * 300 + "Qe4"
    shown = tool.mask(session)
    assert "x" * 40 not in shown, shown
    assert shown.startswith("1BVtsO"), shown
    assert shown.endswith(f"Qe4 ({len(session)} chars)"), shown


def test_a_short_session_is_hidden_entirely():
    tool = _module()
    assert tool.mask("abc") == "***"
    assert tool.mask("") == ""


def test_credentials_are_read_from_the_environment_and_validated(monkeypatch):
    tool = _module()
    monkeypatch.setenv("TG_API_ID", "1234567")
    monkeypatch.setenv("TG_API_HASH", "abcdef0123456789")
    assert tool.credentials() == (1234567, "abcdef0123456789")
    monkeypatch.setenv("TG_API_ID", "not-a-number")
    try:
        tool.credentials()
    except SystemExit as exc:
        assert "TG_API_ID" in str(exc)
    else:  # pragma: no cover - the guard is the point
        raise AssertionError("a non-numeric api id was accepted")


def test_check_survives_a_stats_object_without_len(monkeypatch, capsys):
    """The first real run said "stats access: FAILED - has no len()".

    The session was fine; the check printed len() on a Telethon object. The
    check must report the period and the follower count, never len().
    """
    import sys
    import types

    tool = _module()
    calls: list[str] = []

    class Period:
        from datetime import datetime as _dt

        min_date = _dt(2026, 11, 8)
        max_date = _dt(2026, 12, 8)

    class Value:
        current = 2033
        previous = 1990

    class BroadcastStats:
        period = Period()
        followers = Value()
        views_per_post = Value()

    class Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get_entity(self, name):
            calls.append(name)
            return types.SimpleNamespace(id=2416441486, title="GitHub Open Source")

        def __call__(self, request):
            return BroadcastStats()

    telethon = types.ModuleType("telethon")
    sessions = types.ModuleType("telethon.sessions")
    sessions.StringSession = lambda value=None: value
    sync = types.ModuleType("telethon.sync")
    sync.TelegramClient = Client
    tl = types.ModuleType("telethon.tl")
    functions = types.ModuleType("telethon.tl.functions")
    channels = types.ModuleType("telethon.tl.functions.channels")
    channels.GetFullChannelRequest = lambda entity: None
    stats_mod = types.ModuleType("telethon.tl.functions.stats")
    stats_mod.GetBroadcastStatsRequest = lambda channel, dark: None
    for name, module in (
        ("telethon", telethon), ("telethon.sessions", sessions), ("telethon.sync", sync),
        ("telethon.tl", tl), ("telethon.tl.functions", functions),
        ("telethon.tl.functions.channels", channels),
        ("telethon.tl.functions.stats", stats_mod),
    ):
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setenv("TG_API_ID", "1234567")
    monkeypatch.setenv("TG_API_HASH", "abcdef0123456789")

    assert tool.check("1BVtsOK", "GitHub_Open_Source") == 0
    err = capsys.readouterr().err
    assert "stats access: ok" in err, err
    assert "2033" in err
    assert "no len()" not in err
    assert calls == ["GitHub_Open_Source"]
