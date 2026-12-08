"""The pinned "Start here" post is sent through the Bot API, so it must be valid."""
from __future__ import annotations

import importlib.util
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "tools" / "pin_message.py"
CONTENT = Path(__file__).resolve().parents[1] / "content" / "pinned_start_here.html"


def _module():
    spec = importlib.util.spec_from_file_location("pin_message_tool", TOOL)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_real_message_passes_the_guards():
    module = _module()
    text = CONTENT.read_text(encoding="utf-8")
    assert module.text_problems(text) == []
    assert len(text) < 4096


def test_one_unclosed_tag_is_reported():
    module = _module()
    assert module.text_problems("plain <b>bold") == ["<b> opened 1 times, closed 0"]
    assert module.text_problems("<a>no href</a>")


def test_raw_ampersand_is_reported():
    module = _module()
    assert any("&amp;" in problem for problem in module.text_problems("Rust & C++"))
    assert module.text_problems("Rust &amp; C++") == []


def test_the_payload_turns_the_link_preview_off():
    module = _module()
    payload = module.build_payload("hi", "@chan")
    assert payload["disable_web_page_preview"] is True
    assert payload["parse_mode"] == "HTML"
    assert module.build_payload("hi", "@chan", preview=True)["disable_web_page_preview"] is False
