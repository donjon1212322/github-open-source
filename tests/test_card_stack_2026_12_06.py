"""Owner 06.12: "в карточках иконки стека есть не у всех, в большинстве их нет".

Two causes, both fixed here:

1. ``cards`` drew the stack row only when it had **two or more** entries, and
   the only reliable entry was the primary language - so 73 of 96 published
   posts showed no stack row at all.
2. There was nothing to put in the row: the second and third icons came from a
   keyword match against the description, which almost never fired. GitHub's
   own ``/repos/{repo}/languages`` breakdown is real evidence of what the
   repository is made of, so it is now the second and third entry.
"""
from __future__ import annotations

from ghos_v6 import cards, sources


class FakeApi:
    def __init__(self, languages: dict | None = None) -> None:
        self._languages = languages or {}

    def _get_with_retry(self, path, **kwargs):
        if path.endswith("/languages"):
            return 200, self._languages, None
        return 404, None, None


def test_github_gives_the_language_breakdown_ordered_by_bytes():
    api = sources.GitHubApi.__new__(sources.GitHubApi)
    api._get_with_retry = FakeApi(
        {"JavaScript": 900_000, "HTML": 20_000, "CSS": 15_000, "Shell": 1}
    )._get_with_retry
    assert api.languages("owner/repo") == {
        "JavaScript": 900_000, "HTML": 20_000, "CSS": 15_000, "Shell": 1,
    }


def test_a_broken_languages_call_returns_nothing_instead_of_inventing():
    api = sources.GitHubApi.__new__(sources.GitHubApi)
    api._get_with_retry = lambda path, **kwargs: (500, {"message": "boom"}, None)
    assert api.languages("owner/repo") == {}


def test_the_stack_row_uses_the_breakdown_not_only_the_primary_language():
    candidate = {
        "name": "SoduWork",
        "language": "JavaScript",
        "languages": {"JavaScript": 900_000, "HTML": 20_000, "CSS": 15_000},
        "description": "Orchestrate multi-agent workflows",
        "topics": [],
    }
    labels = [label for label, _icon in cards.stack_icons(candidate)]
    assert labels[:3] == ["JavaScript", "HTML", "CSS"], labels


def test_the_primary_language_stays_first():
    candidate = {
        "language": "Rust",
        "languages": {"Python": 500, "Rust": 900},
        "description": "",
        "topics": [],
    }
    assert [label for label, _ in cards.stack_icons(candidate)][0] == "Rust"


def test_a_tool_named_in_the_description_still_earns_a_slot():
    candidate = {
        "language": "Rust",
        "languages": {"Rust": 900},
        "description": "Self-hosted Electron alternative with a Postgres backend",
        "topics": [],
    }
    labels = [label for label, _ in cards.stack_icons(candidate)]
    assert "Rust" in labels
    assert "Electron" in labels or "Postgres" in labels, labels


def test_a_single_icon_still_draws_the_row(monkeypatch):
    """The regression that hid the icons: `len(stack) > 1` meant 73 posts had none.

    A card with one honest language icon must render the stack row. The row
    painter is spied on instead of the pixels being counted: the question is
    whether the branch runs, and a pixel test would pass by accident once the
    copy block moves down into the same space.
    """
    candidate = {
        "name": "Leanproof",
        "language": "Rust",
        "languages": {"Rust": 100},
        "description": "A tiny provable build cache",
        "topics": [],
    }
    stack = cards.stack_icons(candidate)
    assert len(stack) == 1, stack  # only one icon available...
    painted: list[tuple] = []
    monkeypatch.setattr(cards, "_draw_stack_row", lambda *a, **kw: painted.append(a))
    from pathlib import Path

    with __import__("tempfile").TemporaryDirectory() as tmp:
        path, style = cards.render_project_card(
            candidate,
            {"card_hook": "A tiny provable build cache", "card_subline": "One sentence."},
            Path(tmp) / "card.png",
        )
        assert painted, "the stack row was skipped on a card that has an icon"
        assert path.exists() and path.stat().st_size > 5_000
        assert style


def test_a_language_without_a_logo_gets_its_own_chip_not_a_borrowed_one():
    """There is no Simple Icons mark for Lean or Assembly.

    Borrowing AssemblyScript's logo for "Assembly" or Rust's tree for "Lean"
    would put a false claim on the card, so the row shows the language's own
    short name in the card's ink.
    """
    candidate = {
        "name": "grh-lean",
        "language": "Lean",
        "languages": {"Lean": 980_000, "FakeLang": 10},
        "description": "Formalising the Riemann hypothesis",
        "topics": [],
    }
    labels = [label for label, _ in cards.stack_icons(candidate)]
    assert labels == ["Lean"], labels
    slug = cards.stack_entries(candidate)[0][1]
    assert slug.startswith("code:"), slug


def test_the_stack_row_is_drawn_for_a_single_entry():
    """The second guard that hid the row: `len(entries) <= 1` in the painter.

    The painter is called on a blank page and the ink is counted, so a painter
    that refuses to draw one entry fails here instead of quietly leaving the
    row empty on every Lean or Assembly card.
    """
    from PIL import Image, ImageDraw

    candidate = {
        "name": "grh-lean", "language": "Lean", "languages": {"Lean": 980_000},
        "description": "Formalising the Riemann hypothesis", "topics": [],
    }
    assert len(cards.stack_entries(candidate)) == 1
    page = Image.new("RGB", (1200, 630), "#f7efde")
    painter = ImageDraw.Draw(page)
    cards._draw_stack_row(page, painter, candidate, right_limit=1140)
    box = page.crop((55, 405, 700, 455)).convert("L")
    ink = sum(1 for value in box.getdata() if value < 200)
    assert ink > 200, f"the stack row stayed blank with one entry ({ink} ink pixels)"
