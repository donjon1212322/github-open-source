#!/usr/bin/env python3
"""Where the "shared" metric comes from, and why the weekly average misleads.

Owner 06.12: shares are the only falling metric. Telegram reports channel-level
totals, not per-post forwards, so a weekly average cannot say *which* post was
forwarded. What it can say is whether the level fell or the bursts stopped - and
those are two very different problems with two different fixes.

Usage:
    python3 tools/shares_report.py "<activity xlsx>" [state.json] [--weeks 4]
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import re
import statistics
import sys
import zipfile
from pathlib import Path

SHEET = "Активность"
BURST = 3.0  # a day is a burst when it carries 3x the median day


EXCEL_EPOCH = dt.date(1899, 12, 30)  # the date Excel's serial 1 stands for


def _column_index(reference: str) -> int:
    letters = "".join(ch for ch in reference if ch.isalpha())
    index = 0
    for ch in letters:
        index = index * 26 + (ord(ch.upper()) - 64)
    return index - 1


def _sheet_path(book: zipfile.ZipFile, sheet: str) -> str:
    """Find the XML part for one sheet, by name.

    The report runs in CI where openpyxl is not installed, so the workbook is
    read the same way any xlsx reader does it: a zip of XML parts.
    """
    names = {n.lower(): n for n in book.namelist()}
    workbook = book.read("xl/workbook.xml").decode("utf-8", "replace")
    rels = book.read("xl/_rels/workbook.xml.rels").decode("utf-8", "replace")
    targets = dict(re.findall(r'Id="([^"]+)"[^>]*Target="([^"]+)"', rels))
    targets.update({k: v for v, k in re.findall(r'Target="([^"]+)"[^>]*Id="([^"]+)"', rels)})
    for match in re.finditer(r"<sheet[^>]*>", workbook):
        tag = match.group(0)
        if f'name="{sheet}"' not in tag:
            continue
        rid = re.search(r'r:id="([^"]+)"', tag) or re.search(r'id="([^"]+)"', tag)
        target = targets.get(rid.group(1), "") if rid else ""
        target = target.lstrip("/")
        for candidate in (f"xl/{target}", target, f"xl/{target.split('xl/')[-1]}"):
            if candidate.lower() in names:
                return names[candidate.lower()]
    raise SystemExit(f"no {sheet!r} sheet in the workbook")


def _shared_strings(book: zipfile.ZipFile) -> list[str]:
    try:
        blob = book.read("xl/sharedStrings.xml").decode("utf-8", "replace")
    except KeyError:
        return []
    return [
        "".join(re.findall(r"<t[^>]*>([^<]*)</t>", si))
        for si in re.findall(r"<si>(.*?)</si>", blob, flags=re.S)
    ]


def _cell_value(cell: str, shared: list[str]) -> str:
    kind = re.search(r't="([^"]+)"', cell)
    value = re.search(r"<v>([^<]*)</v>", cell)
    inline = re.search(r"<is>.*?<t[^>]*>([^<]*)</t>", cell, flags=re.S)
    if kind and kind.group(1) == "s" and value:
        index = int(value.group(1))
        return shared[index] if 0 <= index < len(shared) else ""
    if inline:
        return inline.group(1)
    return value.group(1) if value else ""


def _as_date(value: str) -> dt.date | None:
    text = str(value or "").strip()
    if not text:
        return None
    if re.fullmatch(r"\d+(\.0+)?", text):
        serial = int(float(text))
        # 1904 date system is not used by Telegram exports; 1970+ is our data.
        return EXCEL_EPOCH + dt.timedelta(days=serial) if serial > 1000 else None
    for pattern in ("%Y-%m-%d", "%d.%m.%Y", "%Y-%m-%dT%H:%M:%S"):
        try:
            return dt.datetime.strptime(text[: len(pattern) + 6].strip(), pattern).date()
        except ValueError:
            continue
    try:
        return dt.date.fromisoformat(text[:10])
    except ValueError:
        return None


def read_days(path: Path) -> dict[dt.date, tuple[int, int]]:
    if not path.exists():
        raise SystemExit(f"{path} does not exist")
    days: dict[dt.date, tuple[int, int]] = {}
    with zipfile.ZipFile(path) as book:
        shared = _shared_strings(book)
        sheet = book.read(_sheet_path(book, SHEET)).decode("utf-8", "replace")
    for row in re.findall(r"<row[^>]*>(.*?)</row>", sheet, flags=re.S)[1:]:
        values: dict[int, str] = {}
        for cell in re.findall(r"<c[^>]*>.*?</c>|<c[^>]*/>", row, flags=re.S):
            reference = re.search(r'r="([A-Z]+)\d+"', cell)
            if reference:
                values[_column_index(reference.group(1))] = _cell_value(cell, shared)
        date = _as_date(values.get(0, ""))
        if not date:
            continue
        try:
            views = int(float(values.get(1, "") or 0))
            shares = int(float(values.get(2, "") or 0))
        except ValueError:
            continue
        days[date] = (views, shares)
    return days


def read_posts(state_path: Path) -> list[dict]:
    if not state_path.exists():
        return []
    data = json.loads(state_path.read_text(encoding="utf-8"))
    posts = []
    for record in (data.get("published") or {}).values():
        stamp = str(record.get("published_at") or "")
        if len(stamp) < 10:
            continue
        posts.append({
            "date": dt.date.fromisoformat(stamp[:10]),
            "hour": stamp[11:16],
            "name": str(record.get("name") or ""),
            "category": str(record.get("category") or ""),
            "language": str(record.get("language") or ""),
            "slot": str(record.get("slot") or ""),
            "views": int(record.get("views") or 0),
        })
    return posts


def rate(shares: int, views: int) -> float:
    return shares / views * 10_000 if views else 0.0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("activity")
    parser.add_argument("state", nargs="?", default="state.json")
    parser.add_argument("--weeks", type=int, default=4)
    args = parser.parse_args(argv)

    days = read_days(Path(args.activity))
    if not days:
        raise SystemExit("no rows in the activity sheet")
    end = max(days)
    start = end - dt.timedelta(days=7 * args.weeks - 1)
    window = {d: v for d, v in days.items() if start <= d <= end}
    posts = read_posts(Path(args.state))
    by_day: dict[dt.date, list[dict]] = collections.defaultdict(list)
    for post in posts:
        if start <= post["date"] <= end:
            by_day[post["date"]].append(post)

    total_views = sum(v for v, _ in window.values())
    total_shares = sum(s for _, s in window.values())
    median_shares = statistics.median(s for _, s in window.values())
    burst_days = sorted(
        (d for d, (_, s) in window.items() if s >= BURST * max(median_shares, 1))
    )

    print(f"window {start} .. {end} ({len(window)} days)")
    print(f"views {total_views}, shares {total_shares}, "
          f"{rate(total_shares, total_views):.1f} shares per 10k views")
    print(f"median day: {median_shares} shares; burst days: "
          f"{', '.join(str(d) for d in burst_days) or 'none'}")

    burst_shares = sum(window[d][1] for d in burst_days)
    print(f"burst days carry {burst_shares} of {total_shares} shares "
          f"({burst_shares / total_shares * 100:.0f}%) while being "
          f"{len(burst_days)} of {len(window)} days")
    quiet = [window[d][1] for d in window if d not in set(burst_days)]
    print(f"quiet-day average: {statistics.mean(quiet):.1f} shares "
          f"({rate(int(sum(quiet)), int(total_views)):.1f} per 10k views)")
    print()

    for key in ("category", "language", "slot"):
        groups: dict[str, list[float]] = collections.defaultdict(list)
        for d, items in by_day.items():
            views = window.get(d, (0, 0))[0]
            if not views or not items:
                continue
            for share_of_views in {items[0][key]}:
                groups[share_of_views].append(views)
        print(f"share of days by {key}: " + ", ".join(
            f"{name} {len(v)}d" for name, v in sorted(groups.items())
        ))
    print()
    print("burst days, what was posted:")
    for d in burst_days:
        views, shares = window[d]
        names = ", ".join(
            f"{p['name']} ({p['category']}/{p['language']}, {p['slot']})"
            for p in by_day.get(d, [])
        ) or "no post recorded"
        print(f"  {d}  {shares} shares / {views} views  -> {names}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
