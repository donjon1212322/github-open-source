"""Owner 04.12: "имя репозитория... отвлекает" and "в брифе не вышло фото".

The 03.12 AI Brief (message 3680) went out as plain text: ImgBB answered with
a non-JSON error page, every retry failed, the Telegraph fallback produced no
URL, and ``preview_url`` stayed empty. Telegram cannot add a photo to a text
message, but it does re-fetch a link preview on edit - so the card is rendered
again and the same message is edited.
"""
from __future__ import annotations

from ghos_v6 import pipeline
from ghos_v6.formatter import format_project_post
from ghos_v6.state import StateStore


class _Config:
    """Permissive stand-in: Config is frozen, and this path only reads fields."""

    telegram_bot_token = "token"
    telegram_chat_id = "@GitHub_Open_Source"

    def require(self, _name):
        return None

    def __getattr__(self, _name):
        return ""


def _project(**overrides):
    project = {
        "name": "clipy",
        "full_name": "clipy-recorder/clipy",
        "description": "Record your screen and feed it to an agent.",
        "hook": "Record your screen and feed it to an agent.",
        "stars": 1914,
        "forks": 4280,
        "language": "Rust",
        "license": "Apache-2.0",
        "url": "https://github.com/clipy-recorder/clipy",
        "category": "DevTools",
        "topics": ["rust", "ai"],
    }
    project.update(overrides)
    return project


def test_the_first_line_no_longer_repeats_the_repository_name():
    """Two spellings of the same thing in one line: the owner removed it, and
    the repository is still one tap away in the links block."""
    text = format_project_post(_project())
    head = text.split("\n")[0]
    assert "clipy-recorder/clipy" not in head, head
    assert "📦" not in text
    assert "📦" not in head
    assert "whats-a-good-name" not in head
    # the name itself stays, and the link to the repo is still there
    assert "clipy" in head
    assert "https://github.com/clipy-recorder/clipy" in text


def test_a_project_whose_name_is_its_full_name_is_unchanged():
    text = format_project_post(_project(name="pdfcraft", full_name="storytold/pdfcraft"))
    assert text.split("\n")[0].endswith("pdfcraft</b>")


# --- the brief that lost its picture ---------------------------------------

class _FakeTelegram:
    edits: list[tuple] = []

    def __init__(self, *_args, **_kwargs):
        pass

    def edit_text(self, chat_id, message_id, text, *, preview_url=""):
        _FakeTelegram.edits.append((chat_id, message_id, len(text), preview_url))
        return {"message_id": message_id}


def _store_with_brief(tmp_path, *, image_url=""):
    store = StateStore(tmp_path)
    store.data["news_topics"] = [
        {
            "telegram_message_id": 3680,
            "published_at": "2026-12-03T21:53:45.943841Z",
            "image_url": image_url,
            "post_text": "<b>AI Brief</b> text",
            "headline": "Six major model releases",
            "models": ["OpenCode 2.4", "GigaAM-v4", "Megatron-LM"],
            "brief": {
                "headline": "Six major model releases",
                "hook": "Six model families dropped in one week, and none of them shipped a benchmark you can trust.",
                "models": ["OpenCode 2.4", "GigaAM-v4", "Megatron-LM"],
                "stories": [{"title": "a"}, {"title": "b"}, {"title": "c"}],
            },
        }
    ]
    store.save()
    return store


def test_the_brief_gets_its_picture_back_by_editing_the_same_message(monkeypatch, tmp_path):
    _FakeTelegram.edits = []
    store = _store_with_brief(tmp_path)
    monkeypatch.setattr(pipeline, "TelegramClient", _FakeTelegram)
    monkeypatch.setattr(pipeline, "_host_local_image",
                        lambda *a, **k: ("https://i.ibb.co/abc/brief.png", "imgbb"))
    result = pipeline.brief_preview_fix_command(_Config(), store)
    assert result["ok"] is True and result["fixed"] == 1
    assert result["message_id"] == 3680
    assert _FakeTelegram.edits and _FakeTelegram.edits[0][1] == 3680
    assert _FakeTelegram.edits[0][3] == "https://i.ibb.co/abc/brief.png"
    assert store.data["news_topics"][0]["image_url"].startswith("https://")


def test_a_brief_that_already_has_a_picture_is_left_alone(monkeypatch, tmp_path):
    _FakeTelegram.edits = []
    store = _store_with_brief(tmp_path, image_url="https://i.ibb.co/abc/old.png")
    monkeypatch.setattr(pipeline, "TelegramClient", _FakeTelegram)
    result = pipeline.brief_preview_fix_command(_Config(), store)
    assert result["fixed"] == 0 and result["reason"] == "every_brief_has_an_image"
    assert _FakeTelegram.edits == []


def test_no_host_means_no_edit_and_a_clear_reason(monkeypatch, tmp_path):
    _FakeTelegram.edits = []
    store = _store_with_brief(tmp_path)
    monkeypatch.setattr(pipeline, "TelegramClient", _FakeTelegram)
    monkeypatch.setattr(pipeline, "_host_local_image", lambda *a, **k: ("", ""))
    result = pipeline.brief_preview_fix_command(_Config(), store)
    assert result["ok"] is False and result["reason"] == "host_failed"
    assert _FakeTelegram.edits == []


def test_the_broken_brief_is_chosen_over_a_newer_one_that_is_fine(monkeypatch, tmp_path):
    """Picking "the last brief" would skip a post that is missing its picture,
    because a later brief published fine. The target is the newest BRIEF THAT
    IS BROKEN, not the newest brief."""
    _FakeTelegram.edits = []
    store = _store_with_brief(tmp_path)
    store.data["news_topics"].append(
        {
            "telegram_message_id": 3682,
            "published_at": "2026-12-04T01:22:00Z",
            "image_url": "https://i.ibb.co/abc/fine.png",
            "post_text": "<b>AI Brief</b> of the next day",
            "brief": {"headline": "Next day", "hook": "A hook.", "models": ["X"], "stories": []},
        }
    )
    store.save()
    monkeypatch.setattr(pipeline, "TelegramClient", _FakeTelegram)
    monkeypatch.setattr(pipeline, "_host_local_image",
                        lambda *a, **k: ("https://raw.githubusercontent.com/o/n/media/cards/x.png", "github-raw"))
    result = pipeline.brief_preview_fix_command(_Config(), store)
    assert result["fixed"] == 1
    assert result["message_id"] == 3680, result
    assert [edit[1] for edit in _FakeTelegram.edits] == [3680]
