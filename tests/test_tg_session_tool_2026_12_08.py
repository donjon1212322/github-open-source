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
