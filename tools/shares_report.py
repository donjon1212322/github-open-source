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
import statistics
import sys
from pathlib import Path

SHEET = "Активность"
BURST = 3.0  # a day is a burst when it carries 3x the median day


def read_days(path: Path) -> dict[dt.date, tuple[int, int]]:
    import openpyxl  # imported here so the tool is optional for the pipeline

    book = openpyxl.load_workbook(path, data_only=True)
    if SHEET not in book.sheetnames:
        raise SystemExit(f"{path} has no {SHEET!r} sheet")
    days: dict[dt.date, tuple[int, int]] = {}
    for date, views, shares in book[SHEET].iter_rows(min_row=2, values_only=True):
        if isinstance(date, dt.datetime):
            days[date.date()] = (int(views or 0), int(shares or 0))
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
