"""Owner 07.12: "can you replace it in the last brief, or is it unnecessary?"

Replacing the card of an already published brief is the same in-place edit the
03.12 repair used, so the machinery existed - except for one line: the command
returned early whenever the post already had a picture, which is exactly the
case where a *design* change needs to re-render. `force` says "newest brief,
even though it has an image".
"""
from __future__ import annotations

import inspect
from pathlib import Path

from ghos_v6 import pipeline


class FakeConfig:
    telegram_bot_token = "token"
    telegram_chat_id = "@GitHub_Open_Source"
    is_main_target = True
    Gemini_api_key = ""
    imgbb_api_key = "key"

    def require(self, *names):
        return None


class FakeTelegram:
    edits: list[tuple] = []

    def __init__(self, *args, **kwargs):
        pass

    def edit_text(self, chat_id, message_id, text, preview_url=""):
        FakeTelegram.edits.append((message_id, preview_url))


class FakeStore:
    def __init__(self, topics):
        self.data = {"news_topics": topics}
        self.saved = 0

    def event(self, *args, **kwargs):
        pass

    def save(self):
        self.saved += 1


def _brief(message_id: int, published: str, image: str) -> dict:
    return {
        "telegram_message_id": message_id,
        "published_at": published,
        "post_text": "AI Brief text",
        "image_url": image,
        "brief": {
            "headline": "Looped Qwen models and new math proofs",
            "models": ["Qwen4-35B-A3B", "MiniMax M4"],
            "stories": [
                {"title": "Qwen loops", "bullets": ["Achieved 98 percent on SWE-bench"]},
                {"title": "Reliability exam"},
            ],
        },
    }


def test_force_redraws_the_newest_brief_that_already_has_a_picture(monkeypatch, tmp_path):
    FakeTelegram.edits = []
    monkeypatch.setattr(pipeline, "TelegramClient", FakeTelegram)
    monkeypatch.setattr(pipeline, "_host_local_image",
                        lambda config, data, filename="": ("https://i.ibb.co/new.png", "imgbb"))
    store = FakeStore([
        _brief(1, "2026-12-05T21:49:00Z", "https://i.ibb.co/old.png"),
        _brief(2, "2026-12-06T21:49:00Z", "https://i.ibb.co/older.png"),
    ])
    result = pipeline.brief_preview_fix_command(FakeConfig(), store, force=True)
    assert result["ok"] is True and result["fixed"] == 1
    assert result["message_id"] == 2, "the newest brief is the one to redraw"
    assert FakeTelegram.edits[-1] == (2, "https://i.ibb.co/new.png")


def test_without_force_a_post_with_a_working_picture_is_left_alone(monkeypatch):
    FakeTelegram.edits = []
    monkeypatch.setattr(pipeline, "TelegramClient", FakeTelegram)
    store = FakeStore([_brief(3, "2026-12-06T21:49:00Z", "https://i.ibb.co/ok.png")])
    result = pipeline.brief_preview_fix_command(FakeConfig(), store)
    assert result["fixed"] == 0
    assert result["reason"] == "every_brief_has_an_image"
    assert FakeTelegram.edits == []


def test_the_flag_reaches_the_command_from_the_cli_and_the_workflow():
    cli = (Path(__file__).resolve().parent.parent / "src" / "ghos_v6" / "cli.py").read_text("utf-8")
    workflow = (Path(__file__).resolve().parent.parent
                / ".github" / "workflows" / "pipeline.yml").read_text("utf-8")
    assert "brief_preview_fix_command(config, store, force=args.force)" in cli
    assert "ghos-v6 brief-preview-fix \"${card_flags[@]}\"" in workflow
    assert "force_card" in workflow
    assert "force" in inspect.signature(pipeline.brief_preview_fix_command).parameters
