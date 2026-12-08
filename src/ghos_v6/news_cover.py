"""A cover made for the brief article, not cropped from the Telegram card.

The project articles borrow their dev.to cover from the card (letterboxed into
1000x420). A brief has no single project to show, so that treatment says nothing
about it: the reader sees a dark rectangle. This module draws the cover the brief
article actually needs - the model names, big, plus the week - so the one thing
people search for is the one thing they see.

Two hard constraints, both from dev.to's own pipeline:

* ``main_image`` is re-encoded as ``width=1000,height=420,fit=cover``;
* a 1200x627 social card is cut from the same source, which removes roughly 10 %
  of the width on each side.

So all content lives inside x in [100, 900] and y in [26, 394]: whatever dev.to
crops, nothing that matters is lost.
"""
from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
from typing import Any

from PIL import Image, ImageDraw

from .cards import _font

COVER_W, COVER_H = 1000, 420
SAFE_LEFT, SAFE_RIGHT = 100, 900
SAFE_TOP, SAFE_BOTTOM = 26, 394
PAPER = (247, 239, 222)
INK = (17, 17, 17)
BODY = (74, 74, 74)
RED = (179, 52, 42)
RULE = (205, 191, 166)
BRAND = "@GitHub_Open_Source"
MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN",
          "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def _stamp(topic: dict[str, Any]) -> str:
    raw = str(topic.get("published_at") or "")[:10]
    try:
        day = date.fromisoformat(raw)
    except ValueError:
        day = datetime.now().date()
    return f"{day.day:02d} {MONTHS[day.month - 1]} {day.year}"


def _model_names(topic: dict[str, Any]) -> list[str]:
    """Every identifier the brief carries, in its own order."""
    from .news import brief_covered_names  # noqa: PLC0415 - avoids a cycle

    return [str(name).strip() for name in brief_covered_names(topic.get("brief") or {})
            if str(name).strip()]


def cover_headline(topic: dict[str, Any], limit: int = 2) -> str:
    """The model names, in the brief's own order. This is the whole point.

    Two at most: the cover is read at a glance in a feed, and a list of five
    identifiers is a table, not a headline.
    """
    names = _model_names(topic)
    if not names:
        return str(topic.get("headline") or "AI model watch").strip()
    return " · ".join(names[:limit])


def cover_subline(topic: dict[str, Any], limit: int = 120) -> str:
    """The article title, without the model names already shown above."""
    title = " ".join(str(topic.get("article_title") or topic.get("headline") or "").split())
    if not title:
        return ""
    # The article title now leads with the same model names (06.12):
    # "A + B + C: what it needs". Peel a leading separator, then a leading
    # name, and repeat - a single pass leaves "C: ..." behind, because after
    # stripping "A" the next thing is the separator, not "B".
    names = _model_names(topic)
    changed = True
    while changed and title:
        changed = False
        peeled = title.lstrip(" +·:—-,–")
        if peeled != title:
            title, changed = peeled, True
        for name in names:
            if title.lower().startswith(name.lower()):
                title, changed = title[len(name):], True
                break
    title = title.strip()
    if len(title) > limit:
        title = title[:limit].rsplit(" ", 1)[0].rstrip(",.;:") + "…"
    return title


def _clip_to_width(draw: ImageDraw.ImageDraw, text: str, font, width: int) -> str:
    """Trim on a word boundary and say so, instead of cutting mid-word."""
    if draw.textlength(text, font=font) <= width:
        return text
    words = text.split()
    while words and draw.textlength(" ".join(words) + "…", font=font) > width:
        words.pop()
    return " ".join(words).rstrip(",;:·") + "…" if words else ""


def headline_lines(draw: ImageDraw.ImageDraw, topic: dict[str, Any], width: int) -> list[str]:
    """The identifiers, one per line when they do not fit together.

    A separator left dangling at the end of a line ("Qwen4-35B-A3B ·") reads as
    a typo, so the join is dropped rather than the line broken.
    """
    names = [name for name in cover_headline(topic).split(" · ") if name]
    if not names:
        return []
    joined = " · ".join(names)
    if len(names) == 1 or draw.textlength(joined, font=_font("serif", 58, True)) <= width:
        return [joined]
    return names


def also_inside(topic: dict[str, Any], limit: int = 3) -> str:
    """Up to three OTHER story titles, for the empty middle.

    08.12: the line repeated a name printed two lines above it ("… · SGLang 1.0
    Paged Experts for DeepSeek V4 Flash" under "DeepSeek V4 Flash"), so a title
    that carries a name from the headline is skipped.
    """
    stories = topic.get("brief", {}).get("stories") or []
    shown = [name.lower() for name in _model_names(topic)]
    titles = [" ".join(str(item.get("title") or "").split())
              for item in stories if isinstance(item, dict)]
    titles = [title for title in titles
              if title and not any(name and name in title.lower() for name in shown)][:limit]
    return "Also inside: " + " · ".join(titles) if titles else ""


def fit_also_inside(draw: ImageDraw.ImageDraw, topic: dict[str, Any], width: int,
                    limit: int = 3) -> tuple[Any, str]:
    """The "Also inside" line: whole story titles, cut between them, never inside.

    Owner 07.12, on the live card: the line ended "... · OpenAI Exotic
    Four-Spheres…" - a name halved by a character trim reads as a rendering
    bug, not as a design choice. So a title either fits completely or is not
    printed. When one point of type is the difference between one title and
    two, the smaller size wins: content beats an imperceptible size change.
    """
    full = also_inside(topic, limit)
    if not full:
        return None, ""
    prefix = "Also inside: "
    titles = full[len(prefix):].split(" · ")
    one_whole: tuple[Any, str] | None = None
    for size in (18, 17, 16):
        font = _font("sans", size)
        chosen: list[str] = []
        for title in titles:
            if draw.textlength(prefix + " · ".join([*chosen, title]), font=font) > width:
                break
            chosen.append(title)
        if len(chosen) >= 2:
            return font, prefix + " · ".join(chosen)
        if chosen and one_whole is None:
            one_whole = (font, prefix + " · ".join(chosen))
    if one_whole:
        return one_whole
    # Not even the first title fits at the smallest size: shorten it and say so.
    font = _font("sans", 16)
    room = max(40, width - int(draw.textlength(prefix, font=font)))
    return font, prefix + _clip_to_width(draw, titles[0], font, room)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int, max_lines: int) -> list[str]:
    words = str(text or "").split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if draw.textlength(candidate, font=font) <= width:
            current = candidate
            continue
        if current:
            lines.append(current)
        current = word
        if len(lines) == max_lines:
            break
    if current and len(lines) < max_lines:
        lines.append(current)
    return lines


def _fit_title(draw: ImageDraw.ImageDraw, text: str, width: int, height: int) -> tuple[Any, list[str]]:
    for size in (74, 66, 58, 52, 46, 40, 34, 30):
        font = _font("serif", size, True)
        lines = _wrap(draw, text, font, width, 2)
        if len(lines) <= 2 and len(lines) * int(size * 1.16) <= height:
            if lines and draw.textlength(lines[0], font=font) <= width:
                return font, lines
    font = _font("serif", 30, True)
    return font, _wrap(draw, text, font, width, 2)


def render_news_cover(topic: dict[str, Any]) -> bytes:
    """Return a 1000x420 PNG for a brief article's ``main_image``."""
    image = Image.new("RGB", (COVER_W, COVER_H), PAPER)
    draw = ImageDraw.Draw(image)

    draw.text((SAFE_LEFT, SAFE_TOP + 2), "THE OPEN SOURCE DAILY",
              font=_font("serif", 22, True), fill=INK)
    draw.text((SAFE_RIGHT, SAFE_TOP + 6), f"AI BRIEF · {_stamp(topic)}",
              font=_font("sans", 16, True), fill=RED, anchor="ra")
    draw.line((SAFE_LEFT, SAFE_TOP + 44, SAFE_RIGHT, SAFE_TOP + 44), fill=INK, width=3)
    draw.line((SAFE_LEFT, SAFE_TOP + 52, SAFE_RIGHT, SAFE_TOP + 52), fill=RED, width=2)

    width = SAFE_RIGHT - SAFE_LEFT
    lines = headline_lines(draw, topic, width)
    if len(lines) == 1:
        font, lines = _fit_title(draw, lines[0], width, 150)
    else:
        # One identifier per line, at a size that still fits the longer one.
        size = 66
        while size > 30 and any(
            draw.textlength(line, font=_font("serif", size, True)) > width for line in lines
        ):
            size -= 4
        font = _font("serif", size, True)
    y = SAFE_TOP + 72
    for line in lines:
        draw.text((SAFE_LEFT, y), line, font=font, fill=INK)
        y += int(font.size * 1.16)

    subline = cover_subline(topic)
    y += 12
    if subline:
        sub_font = _font("sans", 21)
        for line in _wrap(draw, subline, sub_font, SAFE_RIGHT - SAFE_LEFT, 2):
            draw.text((SAFE_LEFT, y), line, font=sub_font, fill=BODY)
            y += 29

    also_font, line = fit_also_inside(draw, topic, width)
    if line and also_font is not None:
        draw.text((SAFE_LEFT, SAFE_BOTTOM - 96), line, font=also_font, fill=RED)

    draw.line((SAFE_LEFT, SAFE_BOTTOM - 46, SAFE_RIGHT, SAFE_BOTTOM - 46), fill=RULE, width=2)
    draw.text((SAFE_LEFT, SAFE_BOTTOM - 30), "Round-up: what shipped, what it needs, where to start",
              font=_font("sans", 17), fill=BODY)
    draw.text((SAFE_RIGHT, SAFE_BOTTOM - 30), BRAND,
              font=_font("sans", 17, True), fill=RED, anchor="ra")

    out = BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()
