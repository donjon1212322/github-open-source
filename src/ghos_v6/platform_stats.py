"""How the surfaces outside Telegram are doing (owner 04.12, item B).

The channel publishes to dev.to (32 articles) and Bluesky (31 posts), and until
now **nothing measured either of them**: the weekly report counted what was
published, not what it did. So "does the external traffic work?" could only be
answered by opinion.

This module reads the numbers the platforms themselves report:

* dev.to  - ``GET /api/articles/me/published`` carries reactions, comments and,
             where the plan exposes it, page views per article;
* Bluesky - ``app.bsky.feed.getPosts`` carries likes, reposts and replies per
             post; ``app.bsky.actor.getProfile`` carries the follower count.

Nothing here posts anywhere: it is a read-only measurement, and it never raises
into the caller - a platform that is down or not configured simply reports
"unavailable" instead of breaking the report.
"""
from __future__ import annotations

import html
from datetime import date, datetime, timedelta, timezone
from typing import Any

from .http import sanitize

#: How many days of measurements to keep. One sample a day is enough to show a
#: weekly delta; more samples would only make the state file heavier.
KEEP_DAYS = 120


def _now_iso(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).isoformat()


def _delta_label(sample: dict[str, Any], now: datetime | None = None) -> str:
    """Owner 05.12: "the week" is not always seven days - say which day it is.

    A baseline is whatever sample is closest to a week back, within three days,
    so the report must name its date instead of implying exactly seven.
    """
    try:
        when = date.fromisoformat(str(sample.get("date")))
    except ValueError:
        return ""
    gap = ((now or datetime.now(timezone.utc)).date() - when).days
    return f" vs {when.strftime('%d.%m')} ({gap}d ago)"


def _plural(count: Any, word: str) -> str:
    """Owner 04.12: the private report is read by a person, so "1 replies" is out."""
    value = int(count or 0)
    return f"{value} {word if value == 1 else word + 's'}"


def _unavailable(reason: str) -> dict[str, Any]:
    return {"ok": False, "reason": reason, "articles": 0, "views": 0,
            "reactions": 0, "comments": 0}


#: dev.to serves at most 100 articles per page and the account is now past
#: 500 articles, so "read everything" is both slow and useless: the owner's
#: question is whether the surface *brings traffic today*, and a two-year-old
#: article answers a question nobody asked. The stats therefore describe a
#: window, and the page cap only bounds how much we read to find it.
MAX_PAGES = 10
#: Long enough to smooth a quiet week, short enough to react to a change.
WINDOW_DAYS = 30
#: Samples are only comparable with samples from the same measuring code. On
#: 05.12 the Bluesky read was fixed (25 of 33 posts were being measured), so a
#: delta against the 04.12 sample would compare a truncation with a total.
SAMPLE_VERSION = 2


def _article_date(article: dict[str, Any]) -> date | None:
    raw = str(article.get("published_at") or article.get("created_at") or "")
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def devto_stats(client: Any, *, per_page: int = 100, pages: int = MAX_PAGES,
                window_days: int = WINDOW_DAYS,
                now: datetime | None = None) -> dict[str, Any]:
    """Read dev.to counters for the last ``window_days``. Never raises.

    The API returns newest first, so paging stops as soon as a page reaches
    older articles - no need to walk the whole archive to describe a month.
    """
    if not getattr(client, "configured", False):
        return _unavailable("not_configured")
    cutoff = (now or datetime.now(timezone.utc)).date() - timedelta(days=window_days)
    rows: list[dict[str, Any]] = []
    complete = False
    try:
        for page in range(1, max(1, pages) + 1):
            chunk = client.published_articles(per_page=per_page, page=page)
            rows.extend(chunk)
            if len(chunk) < per_page:
                complete = True
                break
            dates = [d for d in (_article_date(item) for item in chunk) if d]
            if len(dates) == len(chunk) and min(dates) < cutoff:
                complete = True
                break
    except Exception as exc:  # noqa: BLE001 - a report must survive a platform
        return _unavailable(f"error: {sanitize(str(exc))[:120]}")
    window = [item for item in rows
              if (d := _article_date(item)) is not None and d >= cutoff]
    views = reactions = comments = 0
    with_views = 0
    for article in window:
        reactions += int(article.get("public_reactions_count") or 0)
        comments += int(article.get("comments_count") or 0)
        page_views = article.get("page_views_count")
        if isinstance(page_views, int):
            views += page_views
            with_views += 1
    per_article = round(views / len(window), 1) if with_views and window else 0.0
    # Owner 06.12: "does the surface bring traffic" is answered by the average,
    # but "which title works" is answered by the best few articles. Titles are
    # the only lever we control on a search surface, so the report names them.
    top: list[dict[str, Any]] = []
    if with_views:
        ranked = sorted(
            (item for item in window if isinstance(item.get("page_views_count"), int)),
            key=lambda item: -int(item.get("page_views_count") or 0),
        )[:3]
        top = [{"title": sanitize(str(item.get("title") or ""))[:90],
                "views": int(item.get("page_views_count") or 0),
                "reactions": int(item.get("public_reactions_count") or 0)}
               for item in ranked]
    return {
        "ok": True,
        "window_days": window_days,
        "articles": len(window),
        "views": views,
        "views_per_article": per_article,
        "views_available": bool(with_views),
        "reactions": reactions,
        "comments": comments,
        "top_articles": top,
        # False means the page cap ran out before the archive did: the window
        # numbers are then a floor, not the whole month.
        "complete": complete,
    }


def bluesky_stats(client: Any, records: list[dict[str, Any]]) -> dict[str, Any]:
    """Read Bluesky counters for the posts we know about. Never raises."""
    return mirror_stats(client, records, "bluesky", "https://bsky.app/profile/")


def mastodon_stats(client: Any, records: list[dict[str, Any]]) -> dict[str, Any]:
    """Same measurement for Mastodon. Absent until the instance lets us in."""
    return mirror_stats(client, records, "mastodon", "")


def mirror_stats(
    client: Any,
    records: list[dict[str, Any]],
    platform: str,
    url_prefix: str,
) -> dict[str, Any]:
    """Counters for a mirror surface: followers plus per-post engagement.

    Both mirrors expose the same three numbers under different names
    (likeCount/repostCount vs favourites/reblogs), which is why this is one
    function with a platform key rather than two copies that drift.
    """
    if not getattr(client, "configured", False):
        return _unavailable("not_configured")
    urls: list[str] = []
    for record in records:
        info = (record.get("crossposts") or {}).get(platform) or {}
        if info.get("status") != "published":
            continue
        url = str(info.get("url") or "")
        if not url_prefix:
            # Mastodon permalinks carry the instance host, which we do not
            # hardcode: any http permalink the client produced is ours.
            ok = url.startswith("http")
        else:
            ok = url.startswith(url_prefix)
        if ok:
            urls.append(url)
    stats: dict[str, Any] = {"ok": True, "posts": 0, "likes": 0, "reposts": 0,
                             "replies": 0, "followers": 0, "missing": 0}
    try:
        profile = client.profile()
        stats["followers"] = int(profile.get("followersCount") or 0)
    except Exception as exc:  # noqa: BLE001
        stats["profile_error"] = sanitize(str(exc))[:120]
    if not urls:
        return stats
    try:
        result = client.metrics(urls)
    except Exception as exc:  # noqa: BLE001
        stats["ok"] = False
        stats["reason"] = f"error: {sanitize(str(exc))[:120]}"
        return stats
    measured = [item for item in result.get("posts") or [] if isinstance(item, dict)]
    stats["posts"] = len(measured)
    # A permalink that comes back empty really is gone from the platform; an
    # unanswered batch is not, so the two are never added together.
    stats["failed_batches"] = int(result.get("failed_batches") or 0)
    stats["missing"] = 0 if stats["failed_batches"] else len(urls) - len(measured)
    for item in measured:
        stats["likes"] += int(item.get("likeCount") or 0)
        stats["reposts"] += int(item.get("repostCount") or 0)
        stats["replies"] += int(item.get("replyCount") or 0)
    return stats


def record_sample(store: Any, sample: dict[str, Any], *, now: datetime | None = None) -> None:
    """Append today's measurement, replacing an earlier sample from the same day."""
    history = store.data.setdefault("external_stats", [])
    if not isinstance(history, list):
        history = []
        store.data["external_stats"] = history
    stamp = (now or datetime.now(timezone.utc)).date().isoformat()
    sample = {"date": stamp, "version": SAMPLE_VERSION, **sample}
    history[:] = [item for item in history if isinstance(item, dict) and item.get("date") != stamp]
    history.append(sample)
    history.sort(key=lambda item: str(item.get("date") or ""))
    del history[:-KEEP_DAYS]


def collect(config: Any, store: Any, *, now: datetime | None = None) -> dict[str, Any]:
    """Measure both external surfaces and store the sample."""
    from .platforms import BlueskyClient, DevToClient, MastodonClient  # local: avoid import cycles

    devto = devto_stats(DevToClient(getattr(config, "dev_api_key", "")))
    bluesky = bluesky_stats(
        BlueskyClient(getattr(config, "bluesky_handle", ""),
                      getattr(config, "bluesky_app_password", "")),
        list((store.data.get("published") or {}).values()),
    )
    mastodon = mastodon_stats(
        MastodonClient(getattr(config, "mastodon_instance", ""),
                       getattr(config, "mastodon_token", "")),
        list((store.data.get("published") or {}).values()),
    )
    sample = {"devto": devto, "bluesky": bluesky, "mastodon": mastodon, "at": _now_iso(now)}
    record_sample(store, sample, now=now)
    store.event("external_stats_collected", devto_articles=devto.get("articles"),
                bluesky_posts=bluesky.get("posts"))
    return sample


def _previous(store: Any, days: int = 7, *, now: datetime | None = None) -> dict[str, Any]:
    """The sample closest to `days` days ago, for a week-over-week delta."""
    history = [item for item in (store.data.get("external_stats") or []) if isinstance(item, dict)]
    if not history:
        return {}
    target = (now or datetime.now(timezone.utc)).date()
    best: dict[str, Any] = {}
    best_gap = 10**6
    for item in history:
        if item.get("version") != SAMPLE_VERSION:
            continue
        try:
            when = date.fromisoformat(str(item.get("date")))
        except ValueError:
            continue
        gap = abs((target - when).days - days)
        if gap < best_gap:
            best, best_gap = item, gap
    return best if best_gap <= 3 else {}


def report_lines(store: Any, *, now: datetime | None = None) -> list[str]:
    """Owner-readable block for the weekly report. Empty when unmeasured."""
    history = [item for item in (store.data.get("external_stats") or []) if isinstance(item, dict)]
    if not history:
        return []
    sample = history[-1]
    previous = _previous(store, 7, now=now)
    devto = sample.get("devto") or {}
    bluesky = sample.get("bluesky") or {}
    lines = ["", "<b>Outside Telegram</b>"]
    if devto.get("ok"):
        days = int(devto.get("window_days") or WINDOW_DAYS)
        if devto.get("views_available"):
            views = (f"{devto.get('views')} views "
                     f"({devto.get('views_per_article')} per article)")
        else:
            views = "views not exposed by the API"
        floor = "" if devto.get("complete") else " (lower bound: page cap reached)"
        delta = ""
        if previous and (previous.get("devto") or {}).get("ok"):
            old = previous["devto"]
            for key, label in (("reactions", "reactions"), ("comments", "comments")):
                change = int(devto.get(key) or 0) - int(old.get(key) or 0)
                if change:
                    delta += f", {label} {change:+d}"
        delta += _delta_label(previous, now) if delta else ""
        lines.append(
            f"dev.to ({days}d): <b>{devto.get('articles')}</b> articles, "
            f"{views}, {_plural(devto.get('reactions'), 'reaction')}, "
            f"{_plural(devto.get('comments'), 'comment')}{floor}{delta}"
        )
        for article in (devto.get("top_articles") or [])[:3]:
            lines.append(
                f"  · {html.escape(str(article.get('title') or ''))[:70]} — "
                f"{article.get('views')} views"
            )
    else:
        lines.append(f"dev.to: unavailable ({devto.get('reason', 'unknown')})")
    if bluesky.get("ok"):
        delta = ""
        if previous and (previous.get("bluesky") or {}).get("ok"):
            old = previous["bluesky"]
            for key in ("followers", "likes", "reposts"):
                change = int(bluesky.get(key) or 0) - int(old.get(key) or 0)
                if change:
                    delta += f", {key} {change:+d}"
        delta += _delta_label(previous, now) if delta else ""
        missing = int(bluesky.get("missing") or 0)
        lines.append(
            f"Bluesky: <b>{bluesky.get('posts')}</b> posts measured, "
            f"{_plural(bluesky.get('likes'), 'like')}, "
            f"{_plural(bluesky.get('reposts'), 'repost')}, "
            f"{_plural(bluesky.get('replies'), 'reply')}, "
            f"{_plural(bluesky.get('followers'), 'follower')}{delta}"
            + (f" ({missing} link(s) not found on the platform)" if missing else "")
            + (f" ({int(bluesky.get('failed_batches') or 0)} batch(es) unanswered)"
               if bluesky.get("failed_batches") else "")
        )
    else:
        lines.append(f"Bluesky: unavailable ({bluesky.get('reason', 'unknown')})")
    mastodon = sample.get("mastodon") or {}
    if mastodon.get("reason") == "not_configured":
        pass  # the instance has not accepted us yet: silence, not a red line
    elif mastodon.get("ok"):
        lines.append(
            f"Mastodon: <b>{mastodon.get('posts')}</b> posts measured, "
            f"{_plural(mastodon.get('likes'), 'favourite')}, "
            f"{_plural(mastodon.get('reposts'), 'boost')}, "
            f"{_plural(mastodon.get('replies'), 'reply')}, "
            f"{_plural(mastodon.get('followers'), 'follower')}"
        )
    elif mastodon.get("reason") and mastodon.get("reason") != "not_configured":
        lines.append(f"Mastodon: unavailable ({mastodon.get('reason')})")
    return lines
