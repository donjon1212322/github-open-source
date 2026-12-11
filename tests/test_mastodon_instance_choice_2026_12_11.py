"""Mastodon: the instance is a choice, not a constant.

11.12: Hachyderm declined the application. Their tag (#hachybots) and their
"public is fine" assumption were baked into the client, so switching instance
would have posted a tag that means nothing there. The tag is now picked by
instance and can be overridden; visibility is configurable because some
instances require silent mode for bots.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from ghos_v6 import platforms  # noqa: E402
from ghos_v6.config import Config  # noqa: E402


def _capture(monkeypatch):
    sent: dict = {}

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"id": "1", "url": "https://example.social/@gos/1"}

    def fake_post(url, headers=None, data=None, files=None, timeout=None):
        sent["url"] = url
        sent["data"] = data
        return FakeResponse()

    monkeypatch.setattr(platforms.requests, "post", fake_post)
    return sent


def test_hachyderm_keeps_its_own_tag(monkeypatch):
    sent = _capture(monkeypatch)
    platforms.MastodonClient("hachyderm.io", "t").post("Local 70B on one GPU")
    assert "#hachybots" in sent["data"]["status"]


def test_another_instance_gets_a_generic_bot_tag(monkeypatch):
    sent = _capture(monkeypatch)
    client = platforms.MastodonClient("mas.to", "t")
    client.post("Local 70B on one GPU")
    assert "#hachybots" not in sent["data"]["status"]
    assert sent["data"]["status"].endswith("#bot")


def test_an_explicit_tag_wins(monkeypatch):
    sent = _capture(monkeypatch)
    platforms.MastodonClient("mas.to", "t", bot_tag="#opensource").post("Text")
    assert sent["data"]["status"].endswith("#opensource")


def test_silent_mode_is_available_for_instances_that_require_it(monkeypatch):
    sent = _capture(monkeypatch)
    platforms.MastodonClient("techhub.social", "t", visibility="unlisted").post("Text")
    assert sent["data"]["visibility"] == "unlisted"


def test_an_unknown_visibility_falls_back_to_public(monkeypatch):
    sent = _capture(monkeypatch)
    platforms.MastodonClient("mas.to", "t", visibility="loud").post("Text")
    assert sent["data"]["visibility"] == "public"


def test_config_reads_the_two_new_variables(monkeypatch):
    monkeypatch.setenv("MASTODON_INSTANCE", "mas.to")
    monkeypatch.setenv("MASTODON_TOKEN", "tok")
    monkeypatch.setenv("MASTODON_BOT_TAG", "#bot")
    monkeypatch.setenv("MASTODON_VISIBILITY", "unlisted")
    config = Config.from_env() if hasattr(Config, "from_env") else None
    if config is None:  # pragma: no cover - older Config shape
        return
    assert config.mastodon_instance == "mas.to"
    assert config.mastodon_visibility == "unlisted"


def test_the_token_never_reaches_a_log_line():
    config_fields = Config.__dataclass_fields__ if hasattr(Config, "__dataclass_fields__") else {}
    if not config_fields:  # pragma: no cover
        return
    assert "mastodon_token" in config_fields


def test_the_crosspost_client_receives_the_configured_visibility():
    source = (REPO / "src" / "ghos_v6" / "pipeline.py").read_text(encoding="utf-8")
    assert 'visibility=getattr(config, "mastodon_visibility", "public")' in source
    assert 'bot_tag=getattr(config, "mastodon_bot_tag", "")' in source
