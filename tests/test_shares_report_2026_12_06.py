"""Owner 06.12: "поделились" is the only metric that falls. Is the level down
or did the bursts stop? The tool answers that, so its arithmetic is pinned."""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import shares_report  # noqa: E402


def build_xlsx(path: Path, rows: list[tuple[dt.date, int, int]]) -> Path:
    from openpyxl import Workbook

    book = Workbook()
    book.remove(book.active)
    sheet = book.create_sheet(shares_report.SHEET)
    sheet.append(("Date", "Просмотры", "Поделились"))
    for date, views, shares in rows:
        sheet.append((dt.datetime(date.year, date.month, date.day), views, shares))
    book.save(path)
    return path


def test_days_are_read_from_the_activity_sheet(tmp_path):
    path = build_xlsx(tmp_path / "a.xlsx", [(dt.date(2026, 12, 1), 900, 5)])
    assert shares_report.read_days(path) == {dt.date(2026, 12, 1): (900, 5)}


def test_a_burst_needle_is_what_the_report_says(tmp_path, capsys):
    base = dt.date(2026, 11, 10)
    rows = [(base + dt.timedelta(days=i), 900, 6) for i in range(27)]
    rows[3] = (base + dt.timedelta(days=3), 900, 40)  # one forward-heavy day
    path = build_xlsx(tmp_path / "a.xlsx", rows)
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"published": {}}), encoding="utf-8")
    assert shares_report.main([str(path), str(state), "--weeks", "4"]) == 0
    out = capsys.readouterr().out
    assert "burst days: 2026-11-13" in out
    assert "burst days carry" in out
    # 40 of 198 shares = 20% from one of 28 days
    assert "20%" in out


def test_posts_are_named_on_the_day_they_went_out(tmp_path, capsys):
    base = dt.date(2026, 11, 10)
    rows = [(base + dt.timedelta(days=i), 900, 6) for i in range(27)]
    rows[0] = (base, 900, 60)
    path = build_xlsx(tmp_path / "a.xlsx", rows)
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"published": {"1": {
        "name": "SoduWork", "category": "DevTools", "language": "JavaScript",
        "slot": "us_morning", "published_at": "2026-11-10T15:13:00+00:00",
        "views": 100}}}), encoding="utf-8")
    shares_report.main([str(path), str(state), "--weeks", "4"])
    out = capsys.readouterr().out
    assert "SoduWork (DevTools/JavaScript, us_morning)" in out


def test_a_missing_state_file_is_not_an_error(tmp_path, capsys):
    path = build_xlsx(tmp_path / "a.xlsx", [
        (dt.date(2026, 12, 1), 900, 5),
        (dt.date(2026, 12, 2), 900, 5),
        (dt.date(2026, 12, 3), 900, 80),
    ])
    shares_report.main([str(path), str(tmp_path / "absent.json")])
    assert "no post recorded" in capsys.readouterr().out
