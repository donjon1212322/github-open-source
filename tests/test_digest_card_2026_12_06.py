"""Owner 06.12: the Sunday digest is the one post readers forward.

A forwarded *picture* used to show five names, their stars and nothing else -
a reader who receives it cannot tell what the projects are or which week it is.
The card now carries one clipped line per pick and the week it covers.
"""
from __future__ import annotations

from pathlib import Path

from ghos_v6 import cards

RECORDS = [
    {"name": "kiri", "language": "Rust", "category": "DevTools", "stars": 5182,
     "published_at": "2026-12-01T01:13:00Z",
     "generated": {"hook": "A container runtime that replaces the Docker Desktop VM"}},
    {"name": "cadcraft", "language": "Rust", "category": "DevTools", "stars": 8376,
     "published_at": "2026-12-06T01:14:00Z",
     "generated": {"hook": "Parametric 3D CAD in the browser"}},
]


def test_the_card_says_which_week_it_covers():
    assert cards._week_label(RECORDS) == "WEEK OF 30 NOV–06 DEC 2026"


def test_a_week_inside_one_month_is_labelled_once():
    records = [{"published_at": "2026-11-20T01:13:00Z"},
               {"published_at": "2026-11-16T01:13:00Z"}]
    assert cards._week_label(records) == "WEEK OF 14–20 NOV 2026"


def test_no_dates_no_label_instead_of_a_wrong_one():
    assert cards._week_label([{"name": "x"}]) == ""


def test_a_long_hook_is_clipped_on_a_word_boundary():
    record = {"generated": {"hook": "word " * 40}}
    line = cards._card_one_liner(record)
    assert line.endswith("…") and len(line) <= 75
    assert not line.strip().endswith("wor…")


def test_a_project_without_copy_gets_no_line_rather_than_an_empty_one():
    assert cards._card_one_liner({"name": "x"}) == ""


def test_the_card_renders_with_the_hooks_and_the_label(tmp_path):
    path = cards.render_digest_card(RECORDS, Path(tmp_path) / "digest.png")
    assert path.exists() and path.stat().st_size > 5_000
