"""Owner 06.12: "поделились" is the only metric that falls. Is the level down
or did the bursts stop? The tool answers that, so its arithmetic is pinned."""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import shares_report  # noqa: E402


def build_xlsx(path: Path, rows: list[tuple[dt.date, int, int]], *, serial: bool = False,
               sheet_name: str | None = None) -> Path:
    """A real xlsx, written without openpyxl: the tool reads the zip itself.

    CI installs only the runtime requirements, so the reader has to work the
    way any spreadsheet app does - on the OOXML parts. ``serial`` writes dates
    the way Telegram's export does (Excel serial numbers), the other mode as
    ISO strings, so both paths are covered.
    """
    import zipfile

    def cell(ref: str, value: object, *, numeric: bool = False) -> str:
        if numeric:
            return f'<c r="{ref}"><v>{value}</v></c>'
        return f'<c r="{ref}" t="inlineStr"><is><t>{value}</t></is></c>'

    body = ['<row r="1">' + cell("A1", "Date") + cell("B1", "Просмотры")
            + cell("C1", "Поделились") + "</row>"]
    for index, (date, views, shares) in enumerate(rows, start=2):
        if serial:
            stamp = (date - shares_report.EXCEL_EPOCH).days
            first = cell(f"A{index}", stamp, numeric=True)
        else:
            first = cell(f"A{index}", date.isoformat())
        body.append(
            f'<row r="{index}">' + first
            + cell(f"B{index}", views, numeric=True)
            + cell(f"C{index}", shares, numeric=True) + "</row>"
        )
    sheet = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>" + "".join(body) + "</sheetData></worksheet>"
    )
    with zipfile.ZipFile(path, "w") as book:
        book.writestr("[Content_Types].xml",
                      '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/'
                      'package/2006/content-types"><Default Extension="xml" ContentType='
                      '"application/xml"/><Default Extension="rels" ContentType="application/'
                      'vnd.openxmlformats-package.relationships+xml"/></Types>')
        book.writestr("_rels/.rels",
                      '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats'
                      '.org/package/2006/relationships"><Relationship Id="rId1" Type="http://'
                      'schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"'
                      ' Target="xl/workbook.xml"/></Relationships>')
        book.writestr("xl/workbook.xml",
                      '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/'
                      'spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/'
                      'officeDocument/2006/relationships"><sheets><sheet name="'
                      + (sheet_name or shares_report.SHEET)
                      + '" sheetId="1" r:id="rId1"/></sheets></workbook>')
        book.writestr("xl/_rels/workbook.xml.rels",
                      '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats'
                      '.org/package/2006/relationships"><Relationship Id="rId1" Type="http://'
                      'schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"'
                      ' Target="worksheets/sheet1.xml"/></Relationships>')
        book.writestr("xl/worksheets/sheet1.xml", sheet)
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


def test_excel_serial_dates_are_read_like_the_export_writes_them(tmp_path):
    """Telegram's export stores dates as serial numbers, not as text."""
    path = build_xlsx(tmp_path / "a.xlsx",
                      [(dt.date(2026, 12, 1), 900, 5), (dt.date(2026, 12, 2), 800, 7)],
                      serial=True)
    assert shares_report.read_days(path) == {
        dt.date(2026, 12, 1): (900, 5), dt.date(2026, 12, 2): (800, 7),
    }


def test_a_workbook_without_the_activity_sheet_is_reported(tmp_path):
    """No sheet, no numbers: an error, not an empty report that reads as zero."""
    path = build_xlsx(tmp_path / "a.xlsx", [(dt.date(2026, 12, 1), 900, 5)], sheet_name="Other")
    try:
        shares_report.read_days(path)
    except SystemExit as error:
        assert "no" in str(error).lower()
    else:  # pragma: no cover - the sheet name is matched literally
        raise AssertionError("a missing sheet must be an error, not an empty report")


def test_a_missing_file_says_so(tmp_path):
    try:
        shares_report.read_days(tmp_path / "absent.xlsx")
    except SystemExit as error:
        assert "does not exist" in str(error)
    else:  # pragma: no cover
        raise AssertionError("a missing workbook must be an error")
