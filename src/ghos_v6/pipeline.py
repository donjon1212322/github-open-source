"""End-to-end autonomous publishing pipeline."""
from __future__ import annotations

import html
import logging
import os
import re
import statistics
import time

import requests
import tempfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import dedup, insights, platform_stats, polls
from .cards import (
    render_ai_brief_card,
    render_ai_brief_card_v5,
    render_digest_card,
)
from .config import Config, telegram_message_link
from .devto_cover import build_devto_cover
from .news_cover import render_news_cover
from .content_adapters import (
    build_crosspost_text,
    fix_indefinite_article,
    fix_repeated_adverb,
    image_alt_text,
    news_article_description,
    news_article_title,
    public_telegram_link,
    with_news_links,
)
from .formatter import CHANNEL_TAG_DIVIDER, format_project_post
from .gate import GateConfig, evaluate, lookalike_installer_reason
from .Gemini import GeminiClient, generate_project_content, is_transient_error
from .rate_limit import GeminiBudget, GeminiDailyCap
from .rumours import (
    filter_recent_rumours, is_rumour_relevant, prune_rumour_memory,
    remember_rumours,
)
from .brief_memory import (
    duplicate_story_ratio, filter_repeated_stories, recent_cluster_keys,
    remember_brief,
)
from .http import download_bytes, sanitize
from .media import choose_visual
from .media_host import ImgBBMediaHost, RawGitHubBranchMediaHost
from .upload import shrink_for_web_preview
from .news import (
    NewsSourceError,
    _clip_preserving,
    brief_card_inside,
    brief_covered_names,
    brief_model_names,
    brief_stories,
    brief_number_facts,
    card_benefit_line,
    card_identifier,
    fix_subject_verb_agreement,
    replace_masthead,
    replace_models_line,
    dedupe_claims,
    extract_primary_urls,
    fetch_primary_text,
    fetch_worldofai_entries,
    synthesize_brief_telegram,
    synthesize_news_article,
    format_ai_brief,
    format_ai_brief_digest,
    select_latest_news_entry,
    synthesize_brief,
)
from .telegram_discovery import build_digest_material
from .platforms import BlueskyClient, DevToClient, MastodonClient, PlatformError
from .rank import obligation_matches, rank_candidates, select_candidate
from .sources import (
    GitHubApi,
    collect_candidates,
    enrich_candidate,
    enrich_candidates,
    map_repo,
)
from .state import StateStore, iso_now, iso_week_key
from .polls_design import (audience_ranking_model, build_obligation,
                           build_week_poll, merge_models, obligation_state,
                           record_poll_result)

from .telegram import TelegramClient, TelegramError, is_fatal_error, is_transient_telegram_error
from .telegraph import TelegraphClient

logger = logging.getLogger(__name__)


# Owner 13.11 ("очень много ошибок, пришли на почту"): seven failed Actions
# runs on 12.11 were recoverable conditions, not broken publishing. Five
# ``poll-close`` runs died because Telegram's ``stopPoll`` answers "poll can't
# be stopped" once the ``open_period`` has already auto-closed the poll; two
# ``news`` runs died because a Gemini 503 escaped to cli.main. Every one of
# them returned exit 1, alerted the owner and made GitHub email a failure,
# while the watchdog recovered the brief 90 minutes later. These reasons are
# honest "skipped, retry" results: ok=True (no failed workflow / no email) but
# NO last_runs marker, so watchdog._has_run() stays false and the slot is
# recovered on a later tick. A real bug still raises.
BRIEF_GEMINI_SKIP = "brief_gemini_unavailable"
ARTICLE_GEMINI_SKIP = "article_gemini_unavailable"
POLL_ALREADY_CLOSED = "poll_already_closed"
MODERATION_TELEGRAM_SKIP = "moderation_telegram_unavailable"


def _mark_transient_skip(store: StateStore, slot: str, reason: str) -> None:
    """Remember that a slot failed because the provider was down, not the work.

    The watchdog used to spend a slot's three recovery attempts on an outage
    it could not fix: on 23.11 the morning project slot was abandoned at 18:00
    after four 503s, and Gemini was answering normally again at 18:14. A
    marker in state lets the watchdog tell "tried three times and it is broken"
    from "tried three times while Google was down".
    """
    if not slot:
        return
    marks = store.data.setdefault("transient_skips", {})
    for old, value in list(marks.items()):
        stamp = _parse_iso((value or {}).get("at"))
        if stamp is None or (datetime.now(timezone.utc) - stamp) > timedelta(days=2):
            del marks[old]
    marks[slot] = {"at": iso_now(), "reason": reason}


def _clear_transient_skip(store: StateStore, slot: str) -> None:
    (store.data.get("transient_skips") or {}).pop(slot, None)


def _transient_gemini_skip(store: StateStore, exc: BaseException, *,
                           event: str, reason: str,
                           slot: str = "") -> dict[str, Any] | None:
    """Turn a temporary model outage into a quiet, retryable no-op.

    Only transient 429/503-style errors are swallowed; a schema bug, a bad
    API key or a local exception still propagates to cli.main and alerts.
    ``slot`` marks the recovery budget as unspent: the watchdog must keep
    trying while the provider is down, not spend its attempts on it.
    """
    if not is_transient_error(exc):
        return None
    detail = sanitize(str(exc))[:300]
    _mark_transient_skip(store, slot, reason)
    store.event(event, reason=reason, error=detail)
    store.save()
    logger.warning("Gemini temporarily unavailable (%s): %s", reason, detail)
    return {"ok": True, "published": False, "reason": reason, "error": detail}


def _poll_already_closed(reason: str) -> bool:
    """Telegram's wording when ``open_period`` expired before stopPoll()."""
    text = reason.lower()
    return any(marker in text for marker in (
        "poll can't be stopped", "poll cannot be stopped",
        "poll already closed", "poll has already been closed",
        "poll is already closed",
    ))


def _parse_iso(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _purge_lookalikes(store: StateStore) -> None:
    """Drop queue entries that a tightened lookalike rule now rejects.

    ``set_queue`` merges yesterday's survivors without re-checking them, which
    is how a second wave of fake installers stayed at #4 and #8 of the live
    queue after the first wave was filtered out. Re-running the check here
    means a stricter rule cleans the queue on the next collect instead of
    waiting for those entries to be published.
    """
    keep: list[dict[str, Any]] = []
    removed: list[str] = []
    for candidate in store.data.get("queue") or []:
        reason = lookalike_installer_reason(candidate)
        if reason:
            removed.append(f"{store.repo_key(candidate)} ({reason})")
            continue
        keep.append(candidate)
    if not removed:
        return
    store.data["queue"] = keep
    store.event("queue_purged_lookalikes", removed=removed)


def _live_obligation(store: StateStore, *, now: datetime | None = None) -> dict[str, Any] | None:
    """The poll promise, if it is still open; expires it on the spot.

    Owner question 23.11: "will what people voted for actually come out?"
    The promise lives in ``state["poll_obligation"]`` with a due date. This
    helper is the single place that decides whether selection should chase
    it, and it is the only place that can expire it - so the promise can
    never be silently forgotten: an expired one leaves an event and a line
    in the weekly report.
    """
    obligation = dict(store.data.get("poll_obligation") or {})
    if not obligation:
        return None
    status = obligation_state(obligation, now=now)
    if status == "open":
        return obligation
    if status == "expired" and obligation.get("status") == "open":
        obligation["status"] = "expired"
        obligation["expired_at"] = iso_now()
        store.data["poll_obligation"] = obligation
        store.event(
            "poll_obligation_expired",
            winner=obligation.get("winner_label") or "",
            terms=(obligation.get("topics") or []) + (obligation.get("keywords") or []),
        )
        store.save()
    return None


def _fulfil_obligation(store: StateStore, candidate: dict[str, Any]) -> None:
    """A published post either keeps the promise or leaves it open."""
    obligation = dict(store.data.get("poll_obligation") or {})
    if obligation.get("status") != "open":
        return
    if not obligation_matches(candidate, obligation):
        return
    obligation["status"] = "fulfilled"
    obligation["fulfilled_repo"] = str(candidate.get("full_name") or "")
    obligation["fulfilled_at"] = iso_now()
    store.data["poll_obligation"] = obligation
    store.event(
        "poll_obligation_fulfilled",
        repo=obligation["fulfilled_repo"],
        winner=obligation.get("winner_label") or "",
        due_at=obligation.get("due_at") or "",
    )


def _poll_winner_preview(
    config: Config,
    store: StateStore,
    candidate: dict[str, Any],
) -> str:
    """The winner card for a Telegram post that keeps a poll promise.

    Owner decision 23.11: the newspaper card is *only* for the Telegram post
    that delivers on a poll, every other platform keeps the standard card.
    So this returns a URL for the Telegram preview and nothing else: the
    caller's ``image_url`` (cross-posts, article, Telegraph) is untouched.

    Any failure returns ``""`` and the caller falls back to the standard
    card - a promise kept is worth more than a nicer picture of it.
    """
    from .cards_poll import render_poll_winner_card  # noqa: PLC0415 - keeps import cost off the hot path

    obligation = dict(store.data.get("poll_obligation") or {})
    if obligation.get("status") != "open" or not obligation_matches(candidate, obligation):
        return ""
    # Owner 23.11: the newspaper states a result only when there is a result.
    # A promise opened off a poll with no counted vote can only exist through a
    # bug in the tally, and a front page that says "the readers chose" over an
    # empty tally is a lie printed in large type. Fall back to the standard card.
    if int(obligation.get("votes") or 0) <= 0:
        store.event(
            "poll_card_skipped",
            repo=str(candidate.get("full_name") or ""),
            reason="no_counted_votes",
        )
        return ""
    closed = _parse_iso(obligation.get("created_at"))
    now = datetime.now(timezone.utc)
    days = max(0, (now.date() - closed.date()).days) if closed else 0
    path = Path(tempfile.mkdtemp(prefix="pollcard-")) / "poll-winner.png"
    try:
        render_poll_winner_card(
            path,
            question=str(obligation.get("question") or ""),
            winner=str(obligation.get("winner_label") or ""),
            repo=str(candidate.get("full_name") or ""),
            description=str(candidate.get("description") or ""),
            votes=int(obligation.get("votes") or 0),
            total=int(obligation.get("total") or 0),
            closed=closed.strftime("%Y-%m-%d") if closed else "",
            published=now.strftime("%Y-%m-%d"),
            days=days,
            issue=len(store.published_records()) + 1,
            tied=bool(obligation.get("tied")),
        )
        hosted, hosted_by = _host_local_image(
            config,
            path.read_bytes(),
            filename="poll-winner.png",
            content_type="image/png",
        )
    except Exception as exc:  # noqa: BLE001 - the card is decoration, the post is the point
        store.event("poll_card_failed", repo=str(candidate.get("full_name") or ""),
                    error=sanitize(str(exc))[:200])
        return ""
    finally:
        try:
            path.unlink()
            path.parent.rmdir()
        except OSError:
            pass
    if not hosted:
        store.event("poll_card_unhosted", repo=str(candidate.get("full_name") or ""))
        return ""
    store.event(
        "poll_card_published",
        repo=str(candidate.get("full_name") or ""),
        url=hosted,
        host=hosted_by or "",
        winner=str(obligation.get("winner_label") or ""),
    )
    store.data.setdefault("poll_obligation", {})["card_url"] = hosted
    return hosted


def requeue_command(config: Config, store: StateStore, repo: str) -> dict[str, Any]:
    """Put one repository back into the queue, deliberately.

    Needed because a transient provider outage used to be recorded as a
    verdict on the project: on 23.11 ``valentderah/totk-pc-recomp`` was
    dropped from the queue and marked seen after two 503s. The fix stops that
    from happening again; this command repairs what it already did. It fetches
    the repository fresh, so the entry is rebuilt from GitHub rather than
    resurrected from a half-deleted record.
    """
    key = str(repo or "").strip().strip("/").lower()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]{1,120}", key):
        return {"ok": False, "requeued": False, "reason": "invalid_repo", "repo": key}
    api = GitHubApi(config.GitHub_token)
    raw = api.repo(key)
    if not raw:
        return {"ok": False, "requeued": False, "reason": "repo_not_found", "repo": key}
    candidate = enrich_candidate(api, map_repo(raw, "requeue"))
    if not candidate.get("repo_id"):
        return {"ok": False, "requeued": False, "reason": "enrich_failed", "repo": key}
    store.data["queue"] = [c for c in store.data.get("queue") or [] if store.repo_key(c) != key]
    store.set_queue([candidate], merge=True)
    store.data.setdefault("seen_repos", {}).pop(key, None)
    store.data.setdefault("publish_failures", {}).pop(key, None)
    store.data["dead_letters"] = [
        item for item in store.data.get("dead_letters") or []
        if str(item.get("repo") or "").lower() != key
    ]
    store.event("candidate_requeued", repo=key, stars=candidate.get("stars"),
                queue=len(store.data.get("queue") or []))
    store.save()
    return {
        "ok": True,
        "requeued": True,
        "repo": key,
        "stars": candidate.get("stars") or 0,
        "queue": len(store.data.get("queue") or []),
    }


def _today_records(store: StateStore, now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    result = []
    for record in store.published_records():
        published = _parse_iso(record.get("published_at"))
        if published and published.date() == now.date():
            result.append(record)
    return result


def _recent_records(store: StateStore, days: int = 7) -> list[dict[str, Any]]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    records = []
    for record in store.published_records():
        published = _parse_iso(record.get("published_at"))
        if published and published >= cutoff:
            records.append(record)
    return sorted(records, key=lambda item: str(item.get("published_at") or ""), reverse=True)


def _safe_image_stem(candidate: dict[str, Any]) -> str:
    """Filesystem-safe stem for an uploaded preview filename."""
    raw = str(candidate.get("full_name") or candidate.get("name") or "project")
    return re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-").lower() or "project"


def _host_local_image(
    config: Config,
    data: bytes,
    *,
    filename: str,
    content_type: str = "image/png",
) -> tuple[str, str]:
    """Host a rendered card and return a public URL ('' on failure).

    Order: ImgBB (owner's required host, real ``image/*`` content type,
    what Telegram previews and Telegraph ``<img>`` tags need) -> legacy
    Telegraph upload. GitHub release assets are *not* in the chain: they
    answer ``application/octet-stream`` with ``content-disposition:
    attachment`` and Telegram drops the preview without an error.
    Callers decide their own final fallback; this helper never
    silently substitutes a different image.
    """
    if not data:
        return "", ""
    # ImgBB is the owner's required host: it serves a real ``image/png``
    # content-type, which is what makes Telegram render a large preview.
    # GitHub release assets answer ``application/octet-stream`` with
    # ``content-disposition: attachment`` and Telegram silently drops the
    # preview, so it must never be the quiet default.
    imgbb = ImgBBMediaHost(getattr(config, "imgbb_api_key", ""))
    if imgbb.configured:
        try:
            return imgbb.upload_image(data, filename=filename, content_type=content_type), "imgbb"
        except Exception as exc:  # noqa: BLE001 - next host is the fallback
            logger.warning(
                "ImgBB upload failed; trying Telegraph as the last host: %s",
                sanitize(str(exc))[:240],
            )
    else:
        logger.error(
            "IMGBB_API_KEY is empty: cards cannot be hosted on ImgBB, so the "
            "post will go out without its preview. Set the secret before publishing."
        )
    # Owner 04.12: ImgBB went "down for maintenance" (HTTP 503 + an HTML page)
    # and the brief published with no picture at all, because the only other
    # candidate was Telegraph's upload endpoint, which answers HTTP 400 for
    # every client. A `media` branch read back through raw.githubusercontent.com
    # serves a real image/png - the fallback Telegram actually previews.
    raw_host = RawGitHubBranchMediaHost(
        getattr(config, "GitHub_token", ""), getattr(config, "GitHub_repository", "")
    )
    if raw_host.configured:
        try:
            return (
                raw_host.upload_image(data, filename=filename, content_type=content_type),
                "github-raw",
            )
        except Exception as exc:  # noqa: BLE001 - next host is the fallback
            logger.warning(
                "GitHub raw media host failed; trying Telegraph as the last host: %s",
                sanitize(str(exc))[:240],
            )
    # GitHub release assets serve ``application/octet-stream`` with
    # ``content-disposition: attachment``; Telegram silently drops the
    # preview for those, so that host is no longer a preview candidate.
    try:
        return (
            TelegraphClient(config.telegraph_access_token).upload_image(
                data, filename=filename, content_type=content_type
            ),
            "telegraph",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Telegraph image upload failed: %s", sanitize(str(exc))[:240])
        return "", ""


def alert_owner(config: Config, title: str, details: str = "") -> None:
    if not config.telegram_bot_token or not config.telegram_owner_chat_id:
        return
    try:
        text = f"<b>{html.escape(title)}</b>"
        if details:
            text += f"\n{html.escape(sanitize(details)[:1200])}"
        TelegramClient(config.telegram_bot_token).send_owner(config.telegram_owner_chat_id, text)
    except Exception:  # noqa: BLE001 - alerting must not mask the original failure
        logger.exception("Owner alert failed")


def unpin_linked_discussion(
    config: Config,
    telegram: TelegramClient | None = None,
    *,
    channel_chat_id: Any = None,
) -> dict[str, Any]:
    """Owner 14.11: keep the linked discussion group, but have NO pinned posts.

    Telegram itself forwards every channel post into the linked discussion
    supergroup and pins it there. The Bot API has no switch for that behaviour;
    ``unpinAllChatMessages`` is the only lever. This clears ALL pins in the
    group, including manual ones - exactly what the owner asked for. Call it
    after every NEW channel post, never after an edit. A missing right or a
    Telegram hiccup is logged, never allowed to fail the publication.
    """
    token = str(getattr(config, "telegram_bot_token", "") or "")
    if not token:
        return {"ok": True, "unpinned": False, "reason": "no_bot_token"}
    client = telegram or TelegramClient(token)
    chat_id = channel_chat_id if channel_chat_id is not None else config.telegram_chat_id
    try:
        channel = client.get_chat(chat_id)
        linked = channel.get("linked_chat_id")
        if not linked:
            return {"ok": True, "unpinned": False, "reason": "no_linked_group"}
        client.api("unpinAllChatMessages", {"chat_id": linked})
        return {"ok": True, "unpinned": True, "linked_chat_id": linked}
    except Exception as exc:  # noqa: BLE001 - a pin must never break publishing
        logger.warning("Discussion unpin skipped: %s", sanitize(str(exc))[:200])
        return {"ok": False, "unpinned": False,
                "reason": "unpin_failed", "error": type(exc).__name__}


def collect_command(
    config: Config,
    store: StateStore,
    *,
    extra_pages: list[int] | None = None,
) -> dict[str, Any]:
    started = iso_now()
    # While a poll promise is open, collect searches its terms explicitly, so
    # the promised topic is present in the pool instead of depending on luck.
    promise = _live_obligation(store)
    terms = []
    if promise:
        terms = list(promise.get("topics") or []) + list(promise.get("keywords") or [])
    candidates = collect_candidates(
        config, extra_pages=extra_pages or [], obligation_terms=terms or None
    )
    suppressed = store.data.get("suppressed") or {}
    candidates = [
        candidate
        for candidate in candidates
        if store.repo_key(candidate) not in suppressed
        and (
            not store.is_published(candidate)
            or dedup.check(candidate, store.data)["verdict"] == "revisit"
        )
    ]
    # Rank with the pool normalisation *and* our own star snapshots, so a
    # young project with a real growth rate is compared on the rate, not on
    # the total (owner rule 23.11).
    candidates = rank_candidates(candidates, seen=store.data.get("seen_repos"))
    api = GitHubApi(config.GitHub_token)
    enriched = enrich_candidates(api, candidates, max_enrich=90)

    gate_cfg = GateConfig()
    passing: list[dict[str, Any]] = []
    rejection_counts: Counter[str] = Counter()
    for candidate in enriched:
        # Keep the committed queue reasonably small; Gemini gets enough
        # README context without storing whole repositories in git.
        readme = str(candidate.get("readme") or "")
        # The README is used by the gate right here and nowhere else: the
        # publish slot re-fetches it before generation. Keeping 14 KB per
        # queued candidate put ~700 KB into a file that is committed on
        # every run, so only a short excerpt survives into state.
        candidate["readme_len"] = len(readme)
        candidate["readme"] = ""
        candidate["readme_excerpt"] = readme[:1_200]
        decision = evaluate(candidate, gate_cfg)
        candidate["is_hidden_gem"] = decision.is_hidden_gem
        candidate["is_dual_use"] = decision.is_dual_use
        if decision.ok:
            passing.append(candidate)
            store.mark_seen(candidate, "queued")
        else:
            reason = ",".join(decision.reasons) or "unknown"
            rejection_counts.update(decision.reasons or ["unknown"])
            store.mark_seen(candidate, f"rejected:{reason}")

    passing = rank_candidates(passing, seen=store.data.get("seen_repos"))
    # The queue is a buffer, not a warehouse: three slots a day means a
    # week of fuel is ~21 posts. Anything beyond that is inventory that
    # gets stale (stars change, projects get archived) and bloats the
    # committed state file. 28 = 9 days at the current cadence.
    queue = passing[:28]
    store.set_queue(queue)
    # The merge in set_queue keeps yesterday's unpublished candidates, and a
    # candidate that passed the gate yesterday is never re-checked. That is how
    # the second wave of fake installers ("ultraedit-pro-crack",
    # "soundpad-registration") sat at #4 and #8 of the live queue after the
    # first wave was already filtered out. Re-run the lookalike check on what
    # survived, so tightening the rule cleans the queue on the next collect
    # instead of waiting for those entries to be published.
    _purge_lookalikes(store)
    # The merge in set_queue keeps yesterday's unpublished candidates. Their
    # scores were percentiles of a different pool, so the final queue is
    # ranked again as one pool: otherwise a stale number silently outranks a
    # fresh one.
    store.data["queue"] = rank_candidates(
        list(store.data.get("queue") or []), seen=store.data.get("seen_repos")
    )
    store.data.setdefault("last_runs", {})["collect"] = {
        "started_at": started,
        "finished_at": iso_now(),
        "discovered": len(candidates),
        "enriched": len(enriched),
        "passed_gate": len(passing),
        "queued": len(queue),
        "rejections": dict(rejection_counts),
    }
    store.event(
        "collect_completed",
        discovered=len(candidates),
        enriched=len(enriched),
        passed_gate=len(passing),
        queued=len(queue),
        rejections=dict(rejection_counts),
    )
    store.save()
    return {
        "ok": True,
        "discovered": len(candidates),
        "enriched": len(enriched),
        "passed_gate": len(passing),
        "queued": len(queue),
        "top": [candidate.get("full_name") for candidate in queue[:5]],
        "rejections": dict(rejection_counts),
    }


def _public_record_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    keep = (
        "repo_id",
        "id",
        "name",
        "full_name",
        "url",
        "description",
        "homepage",
        "language",
        "stars",
        "forks",
        "open_issues",
        "contributors_count",
        # Owner 06.12: the card shows a stack row, and the weekly report can
        # now say what the week was made of. Kept in state so a re-render does
        # not need another API call.
        "languages",
        "topics",
        "license",
        "created_at",
        "pushed_at",
        "updated_at",
        "sources",
        "hn_points",
        "score",
        "is_hidden_gem",
        "is_dual_use",
        "media_urls",
    )
    return {key: candidate.get(key) for key in keep if key in candidate}


def _article_markdown(record_candidate: dict[str, Any], generated: dict[str, Any]) -> str:
    """Telegraph wrapper: standfirst + snapshot, then the long breakdown.

    The article is part of the Telegram funnel: a small follow line up
    top and a clear discussion/follow CTA at the end, not repo links
    only.
    """
    markdown = str(generated.get("article_markdown") or "").strip()
    lines = markdown.splitlines()
    if lines and lines[0].lstrip().startswith("# "):
        markdown = "\n".join(lines[1:]).strip()
    hook = str(generated.get("hook") or record_candidate.get("description") or "").strip()
    lic = record_candidate.get("license")
    license_name = ""
    if isinstance(lic, dict):
        license_name = str(lic.get("spdx_id") or lic.get("name") or "")
    elif lic:
        license_name = str(lic)

    snapshot_lines: list[str] = []
    if record_candidate.get("full_name"):
        snapshot_lines.append(f"- **Repository:** {record_candidate['full_name']}")
    if record_candidate.get("language"):
        snapshot_lines.append(f"- **Language:** {record_candidate['language']}")
    if license_name:
        snapshot_lines.append(f"- **License:** {license_name}")
    try:
        snapshot_lines.append(
            f"- **Stars:** {int(record_candidate.get('stars') or 0):,}".replace(",", " ")
        )
    except (TypeError, ValueError):
        pass
    try:
        if record_candidate.get("forks") is not None:
            snapshot_lines.append(
                f"- **Forks:** {int(record_candidate.get('forks') or 0):,}".replace(",", " ")
            )
    except (TypeError, ValueError):
        pass

    intro = ""
    if hook:
        intro += f"**{hook}**\n\n"
    if snapshot_lines:
        intro += "**Repository snapshot**\n\n" + "\n".join(snapshot_lines) + "\n\n"
    intro += "*Daily open-source picks: [GitHub Open Source on Telegram](https://t.me/GitHub_Open_Source)*\n\n"

    links = [
        "- [Discuss this pick and get daily finds on Telegram](https://t.me/GitHub_Open_Source)",
        f"- [GitHub repository]({record_candidate.get('url')})",
    ]
    if record_candidate.get("homepage"):
        links.append(f"- [Project homepage]({record_candidate['homepage']})")
    return (
        intro
        + markdown
        + "\n\n## Continue exploring\n\n"
        + "\n".join(links)
        + "\n\n**Get the next pick in Telegram:** "
        "[Follow GitHub Open Source](https://t.me/GitHub_Open_Source)"
        + "\n\n*Curated from the repository README and metadata. "
        "No hands-on test is claimed; evaluate it in a sandbox before production use.*\n"
    )

MAX_PROJECT_POSTS_PER_DAY = 3


def midday_post_enabled() -> bool:
    """The 18:13Z chair. On by default; only an explicit "off" retires it.

    Owner 04.12 ran a two-week experiment with two posts a day. It is closed
    with a negative result: the channel fell to 3.4 posts a day in December
    against 3.9 in November, and the October-November frequency table prices
    the fourth post at +109 views a day (3 posts -> 658, 4 -> 767), while the
    missing chair cost roughly 55 a day. Reshaping the brief was tested and
    moved nothing, so the reach is in the number of posts.

    The switch lives here, in the one function every caller can reach, because
    on 06.12 the owner looked at the channel and saw three posts a day while
    the code claimed two. The cron route was gated, the external Cloudflare
    clock was not: it dispatches ``publish`` with ``slot=us_midday`` every day,
    and ``publish_slot`` had no idea the chair was retired. A rule that only
    one of three clocks obeys is not a rule.

    Rollback stays an env change, not a deploy: MIDDAY_POST_ENABLED=false.
    """
    return (os.getenv("MIDDAY_POST_ENABLED") or "true").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }
# A provider-wide capacity spike (503 "high demand", 429 quota) or a dropped
# connection says nothing about the project it interrupted. It must not count towards the per-candidate
# failure budget and must never remove anything from the queue: on 23.11 two
# spikes in a row deleted a healthy candidate (valentderah/totk-pc-recomp) as
# if the project itself were unwritable.
CAPACITY_ERROR_CLASSES = frozenset({"capacity_503", "quota_429", "network"})
TRANSIENT_SKIP_REASONS = frozenset({"gemini_capacity"})


def _publish_slot_key(slot: str) -> str:
    return f"publish:{slot}"


def _publish_slot_done_today(store: StateStore, slot: str) -> bool:
    """A late GitHub cron must not repeat a slot the watchdog already recovered.

    Owner decision (2026-11-06): the 10:13 Minsk cron arrived at 18:04 and
    published a second project under the morning slot, consuming the
    three-a-day quota that belonged to the last slot. Manual dispatches stay
    exempt: they are explicit operator commands, not a scheduler retry.
    """
    if slot == "manual":
        return False
    info = (store.data.get("last_runs", {}).get(_publish_slot_key(slot)) or {})
    finished = _parse_iso(info.get("finished_at"))
    return bool(finished and finished.date() == datetime.now(timezone.utc).date())


def _remember_publish_slot(store: StateStore, slot: str, *, repo: str,
                           message_id: int | None) -> None:
    """Write the proof of a published slot AND forget the outage that delayed it.

    Owner 24.11: the successful path used to write ``last_runs`` on its own and
    never cleared ``transient_skips``. On 24.11 the morning slot published at
    17:06 after three 503s and the stale mark stayed in state for the rest of
    the day (it is still there at 18:16), widening the watchdog's retry budget
    for a slot that was already done. One helper for both facts.
    """
    _clear_transient_skip(store, _publish_slot_key(slot))
    store.data.setdefault("last_runs", {})[_publish_slot_key(slot)] = {
        "finished_at": iso_now(),
        "repo": repo,
        "telegram_message_id": message_id,
    }


def _finish_publish_slot(store: StateStore, slot: str, result: dict[str, Any]) -> None:
    """Record an honest refusal so the watchdog retires the slot on a fact.

    ``daily_limit_reached`` is a completed slot: nothing is left to publish in
    these UTC days. Without this marker the watchdog treated
    ``publish:us_midday`` as missed and escalated to a warning every 30 minutes.
    """
    _clear_transient_skip(store, _publish_slot_key(slot))
    store.data.setdefault("last_runs", {})[_publish_slot_key(slot)] = {
        "finished_at": iso_now(),
        "reason": result.get("reason") or "done",
        "published": bool(result.get("published")),
        "published_today": result.get("published_today", ""),
        "repo": result.get("repo", ""),
    }
    store.save()


def _crosspost_due(now: datetime | None = None) -> datetime:
    """Crossposts wait until the day's last project slot.

    A crosspost sent 30 minutes after the morning post would crown the
    morning post before the later projects exist. 18:00 UTC is a floor; the
    18:17Z crosspost lands after the 18:13Z last slot, so the winner is
    chosen from the whole day.
    """
    now = now or datetime.now(timezone.utc)
    due = now + timedelta(minutes=30)
    if due.hour < 18:
        due = due.replace(hour=18, minute=0, second=0, microsecond=0)
    return due


def publish_slot(config: Config, store: StateStore, slot: str = "manual") -> dict[str, Any]:
    # Checked before the token and before anything else: a retired chair must
    # be refused identically whether it arrived from the GitHub cron, the
    # external Cloudflare clock, the watchdog or a hand-run dispatch.
    if slot == "us_midday" and not midday_post_enabled():
        store.event("publish_skipped", slot=slot, reason="midday_chair_disabled")
        result = {"ok": True, "published": False,
                  "reason": "midday_chair_disabled", "slot": slot}
        _finish_publish_slot(store, slot, result)
        return result
    config.require("TELEGRAM_BOT_TOKEN")
    chat_id = config.telegram_chat_id
    # Owner decision (2026-11-06): idempotent slots. GitHub schedule is
    # best-effort and may deliver a cron hours late, after the watchdog has
    # already recovered that slot. Without this guard the late cron published
    # a second project and ate the daily quota.
    if _publish_slot_done_today(store, slot):
        store.event("publish_skipped", slot=slot, reason="slot_already_done")
        store.save()
        return {"ok": True, "published": False, "reason": "slot_already_done", "slot": slot}
    # The three-a-day limit lived only in the cron. A manual run, a retried
    # job or a fourth slot added later would have posted a fourth project and
    # nobody would have noticed until the channel looked wrong. The limit is
    # the owner's rule, so it belongs in code.
    already_today = len(_today_records(store))
    if already_today >= MAX_PROJECT_POSTS_PER_DAY:
        store.event(
            "publish_skipped",
            slot=slot,
            reason="daily_limit_reached",
            published_today=already_today,
        )
        result = {
            "ok": True,
            "published": False,
            "reason": "daily_limit_reached",
            "slot": slot,
            "published_today": already_today,
        }
        _finish_publish_slot(store, slot, result)
        return result
    # Owner 24.11: on Sunday the 18:13Z chair belongs to the weekly digest and
    # its poll. cli routes the cron by weekday, so this is the second barrier
    # for a stale dispatch or a watchdog recovery: no project post there.
    if slot == "us_midday" and datetime.now(timezone.utc).weekday() == 6:
        store.event("publish_skipped", slot=slot, reason="sunday_digest_slot")
        result = {"ok": True, "published": False, "reason": "sunday_digest_slot", "slot": slot}
        _finish_publish_slot(store, slot, result)
        return result
    if not store.data.get("queue"):
        collect_command(config, store)

    telegram = TelegramClient(config.telegram_bot_token)
    Gemini = GeminiClient(config.Gemini_api_key, config.Gemini_model,
                      budget=GeminiBudget(store),
                      fallback_model="gemini-3.1-flash-lite",
                      http_retries=0, retry_post=False,
                      daily_cap=GeminiDailyCap(store))
    api = GitHubApi(config.GitHub_token)
    gate_cfg = GateConfig()
    # One Gemini call per published post, never per queued candidate: the
    # queue is ranked deterministically, so generating copy for projects that
    # may never be posted would burn quota for nothing. The cap also bounds
    # the worst case (a run of rejected candidates) to 4 calls, not 10.
    max_attempts = 4
    attempts = 0

    while attempts < max_attempts:
        attempts += 1
        published_today = _today_records(store)
        # Owner question 23.11: "same themes again". The day-scoped diversity
        # band could not see yesterday's posts, so the first slot of every day
        # picked the raw top of the queue. The seven-day list is passed to the
        # same selector; it only subtracts from near-equal candidates.
        published_week = _recent_records(store, days=7)
        candidate = select_candidate(
            list(store.data.get("queue") or []),
            published_today,
            merge_models(store.data.get("value_model"),
                         audience_ranking_model(store.data.get("audience_profile"))),
            published_week,
            _live_obligation(store),
        )
        if candidate is None:
            store.event("publish_skipped", slot=slot, reason="no_candidate")
            store.save()
            return {"ok": True, "published": False, "reason": "no_candidate", "slot": slot}

        key = store.repo_key(candidate)
        try:
            candidate = enrich_candidate(api, dict(candidate), force=True)
            candidate["readme"] = str(candidate.get("readme") or "")[:20_000]
        except Exception as exc:  # noqa: BLE001
            logger.warning("Selected candidate refresh failed for %s: %s", key, type(exc).__name__)

        verdict = dedup.check(candidate, store.data)
        if verdict["verdict"] == "duplicate":
            store.pop_queue_candidate(key)
            store.mark_seen(candidate, f"duplicate:{verdict['reason']}")
            store.event("publish_candidate_duplicate", repo=key, reason=verdict["reason"])
            store.save()
            continue
        if verdict["verdict"] == "revisit":
            candidate["revisit_of"] = key
            candidate["revisit_reason"] = verdict["reason"]

        pre_decision = evaluate(candidate, gate_cfg)
        if not pre_decision.ok:
            store.pop_queue_candidate(key)
            store.mark_seen(candidate, "rejected:" + ",".join(pre_decision.reasons))
            store.event("publish_candidate_rejected", repo=key, reasons=pre_decision.reasons, stage="pre_llm")
            store.save()
            continue
        candidate["is_hidden_gem"] = pre_decision.is_hidden_gem
        candidate["is_dual_use"] = pre_decision.is_dual_use

        generated = generate_project_content(Gemini, candidate)
        if not generated.get("llm_used"):
            error_class = str(generated.get("error_class") or "unknown")
            if error_class in CAPACITY_ERROR_CLASSES:
                # Congested provider, untouched queue. The watchdog retries the
                # slot; a green-ish run tells the owner only what it is: noise
                # from Google, not a fault in the channel.
                _mark_transient_skip(store, _publish_slot_key(slot), "gemini_capacity")
                store.event("publish_skipped", slot=slot, reason="gemini_capacity",
                            repo=key, gemini_error_class=error_class)
                store.save()
                return {
                    "ok": False,
                    "published": False,
                    "reason": "gemini_capacity",
                    "repo": key,
                    "queue_unchanged": True,
                    "retry": True,
                    "gemini_error_class": error_class,
                }
            # No model, no verdict. Retry once, but a project the model keeps
    # failing on must not block the queue forever.
            failures = store.data.setdefault("publish_failures", {})
            count = int(failures.get(key, 0)) + 1
            failures[key] = count
            if count >= 2:
                store.pop_queue_candidate(key)
                store.mark_seen(candidate, "gemini_failed_twice")
                store.add_dead_letter(
                    {
                        "repo": key,
                        "platform": "gemini",
                        "error": "gemini_unavailable twice",
                        "created_at": iso_now(),
                        "note": "removed from queue after 2 model failures",
                    }
                )
                store.event("publish_candidate_dead", repo=key, reason="gemini_failed_twice", failures=count)
                store.save()
                return {
                    "ok": False,
                    "published": False,
                    "reason": "gemini_failed_twice",
                    "repo": key,
                    "candidate_removed": True,
                }
            store.event("publish_skipped", slot=slot, reason="gemini_unavailable",
                        repo=key, failures=count,
                        gemini_error_class=str(generated.get("error_class") or "unknown"))
            store.save()
            return {
                "ok": False,
                "published": False,
                "reason": "gemini_unavailable",
                "repo": key,
                "queue_unchanged": True,
                "failures": count,
            }
        candidate["safety"] = generated.get("safety")
        post_decision = evaluate(candidate, gate_cfg, require_safety=True)
        candidate["is_dual_use"] = bool(
            post_decision.is_dual_use or generated.get("safety") == "dual_use"
        )
        candidate["is_hidden_gem"] = post_decision.is_hidden_gem
        if not post_decision.ok:
            store.pop_queue_candidate(key)
            store.mark_seen(candidate, "rejected:" + ",".join(post_decision.reasons))
            store.event(
                "publish_candidate_rejected",
                repo=key,
                reasons=post_decision.reasons,
                stage="post_llm",
                safety_reason=generated.get("safety_reason") or "",
            )
            store.save()
            continue

        issue_number = len(store.published_records()) + 1
        visual = choose_visual(candidate, generated, issue_number=issue_number)
        telegraph = TelegraphClient(config.telegraph_access_token)
        image_url = visual.url
        effective_visual_kind = visual.kind
        visual_host = "readme" if visual.kind == "readme" else ""
        if visual.kind == "readme" and visual.data:
            # A README image used to be passed through as the vendor's own
            # URL. That makes the post depend on a third-party host staying
            # up and on its hotlink policy, and it leaves nothing on ImgBB —
            # while cross-posts and the article both reuse image_url. Host a
            # shrunk copy on ImgBB; keep the original URL if the upload
            # fails so a good picture is never lost to a hosting error.
            hosted, hosted_by = _host_local_image(
                config,
                shrink_for_web_preview(visual.data),
                filename=_safe_image_stem(candidate) + "-readme-preview.jpg",
                content_type="image/jpeg",
            )
            if hosted:
                image_url = hosted
                visual_host = hosted_by
        if visual.kind == "card" and visual.data:
            hosted, hosted_by = _host_local_image(
                config,
                # Preview crawlers need a small, real image/* file; the
                # PNG stays the master for Telegraph and dev.to covers.
                shrink_for_web_preview(visual.data),
                filename=(visual.local_path.stem if visual.local_path else "cover") + "-preview.jpg",
                content_type="image/jpeg",
            )
            if hosted:
                image_url = hosted
                visual_host = hosted_by
            else:
                # Owner decision (2026-11-04): a failed image host must never
                # degrade to GitHub's generic repository card. Keep no image
                # and let our own Telegraph page be the link preview instead.
                image_url = ""
                effective_visual_kind = "text"
                visual_host = "no_preview"
                store.event("card_host_failed", repo=key, fallback="no_preview")

        telegraph_url = ""
        article_markdown = _article_markdown(candidate, generated)
        if config.feature_telegraph and telegraph.configured:
            try:
                page = telegraph.create_page(
                    title=str(generated.get("article_title") or candidate.get("name") or "Project breakdown"),
                    markdown=article_markdown,
                    image_url=image_url,
                    image_caption=str(candidate.get("full_name") or ""),
                )
                telegraph_url = str(page.get("url") or "")
            except Exception as exc:  # noqa: BLE001
                logger.warning("Telegraph publish failed; continuing: %s", sanitize(str(exc))[:250])
                store.event("telegraph_failed", repo=key, error=sanitize(str(exc))[:250])

        format_input = dict(candidate)
        format_input.update(
            {
                "hook": generated.get("hook"),
                "readme_summary": generated.get("summary"),
                "primary_use_case": generated.get("summary"),
                "key_features": generated.get("key_features"),
                "who_for": generated.get("who_for"),
                "why_now": generated.get("why_now"),
                "verdict": generated.get("verdict"),
                "quick_start": generated.get("quick_start"),
                "discussion_question": generated.get("discussion_question"),
                "category": generated.get("category") or candidate.get("category"),
                "is_dual_use": candidate.get("is_dual_use"),
                # The editorial history is what makes the post a story, not
        # a spec sheet. It was generated and paid for; pass it through.
                "scene": generated.get("scene"),
                "tension": generated.get("tension"),
                "turn": generated.get("turn"),
            }
        )
        text_html = format_project_post(format_input, telegraph_url=telegraph_url)
        # The owner's format: the long post is the message itself, and the
        # rendered card rides on top as a large link preview. A photo post
        # cannot carry long text at all (caption ceiling is 1024 chars), so
        # publishing as a photo would silently cost the story.
        # Never point the preview at the repository URL: Telegram would
        # unfold GitHub's default OpenGraph image, which the owner rejected.
        preview_url = image_url or telegraph_url
        # Only Telegram, only when this post keeps a poll promise.
        poll_card_url = _poll_winner_preview(config, store, candidate)
        if poll_card_url:
            preview_url = poll_card_url
            visual_host = visual_host or "poll_card"
        try:
            sent = telegram.send_project(
                chat_id,
                text_html,
                preview_url=preview_url,
                github_url=str(candidate.get("url") or ""),
                telegraph_url=telegraph_url,
                homepage_url=str(candidate.get("homepage") or ""),
            )
        except Exception as exc:  # noqa: BLE001 - one bad candidate must not block the queue
            error = sanitize(str(exc))[:400]
            if is_fatal_error(exc):
                # 401/403, chat not found, network failure/timeout: abort the
                # slot and keep the candidate. The owner must fix the config;
                # dropping the project would lose it silently.
                if "timeout" in error.lower() or "connection" in error.lower() or "network" in error.lower():
                    store.data.setdefault("suppressed", {})[key] = {
                        "reason": "telegram_uncertain",
                        "at": iso_now(),
                        "error": error,
                    }
                store.event("publish_failed", repo=key, error=error, candidate_kept=True, fatal=True)
                store.save()
                logger.warning("Publish aborted for %s; candidate kept: %s", key, error)
                return {
                    "ok": False,
                    "published": False,
                    "reason": "telegram_failed",
                    "repo": key,
                    "candidate_kept": True,
                    "error": error,
                }
            # A message-level error (bad URL, caption too long): remove this
            # candidate and record it for a human.
            store.pop_queue_candidate(key)
            store.mark_seen(candidate, "publish_error")
            store.add_dead_letter(
                {
                    "repo": key,
                    "platform": "telegram",
                    "error": error,
                    "created_at": iso_now(),
                    "telegraph_url": telegraph_url,
                    "note": "removed from queue; may or may not have been sent",
                }
            )
            store.event("publish_failed", repo=key, error=error, candidate_removed=True)
            store.save()
            logger.warning("Publish failed for %s; candidate removed: %s", key, error)
            continue
        store.event("published_as_text", repo=key, preview_host=visual_host or "none")
        unpin_linked_discussion(config, telegram, channel_chat_id=chat_id)
        message_id = int(sent.get("message_id") or 0)
        due = _crosspost_due()
        record = _public_record_candidate(candidate)
        record.update(
            {
                "generated": generated,
                "category": generated.get("category") or "",
                "published_at": iso_now(),
                "slot": slot,
                "telegram_chat_id": chat_id,
                "telegram_message_id": message_id,
                "telegram_link": telegram_message_link(
                    chat_id,
                    message_id,
                    main=config.is_main_target,
                ),
                "telegraph_url": telegraph_url,
                "image_url": image_url,
                "visual_kind": effective_visual_kind,
                "description_fp": dedup.description_fingerprint(str(candidate.get("description") or "")),
                "readme_fp": dedup.readme_fingerprint(dedup.readme_for_fingerprint(candidate)),
                "revisit_of": candidate.get("revisit_of") or "",
                "revisit_reason": candidate.get("revisit_reason") or "",
                "visual_host": visual_host,
                "card_style": visual.card_style,
                "crossposts": {
                    "bluesky": {"status": "pending" if config.feature_bluesky else "disabled", "due_at": due.isoformat(), "attempts": 0},
                    "mastodon": {"status": "pending" if config.feature_mastodon else "disabled", "due_at": due.isoformat(), "attempts": 0},
                },
                "articles": {},
            }
        )
        if not config.is_main_target:
            # state.json is public. Never commit the private test-channel id
            # or its t.me/c link; the operator can find the post in Telegram.
            record["telegram_chat_id"] = "test"
            record["telegram_link"] = ""
        store.record_published(record)
        store.mark_seen(record, "published")
        # Was this the project the closed poll promised? Then the promise is
        # kept in fact, not in a log line.
        _fulfil_obligation(store, candidate)
        # A successful publish must clear the retry counter; otherwise the
        # next transient failure on a revisit would dead-letter the repo.
        store.data.get("publish_failures", {}).pop(key, None)
        _remember_publish_slot(store, slot, repo=key, message_id=message_id)
        store.save()
        # Owner 16.12: "нет карточки в посте" is a defect even when the reason
        # is Telegram's own preview picker. posts 3714 and 3724 went out with
        # no picture and nothing in the log: send_text had retried, Telegram
        # still dropped the preview, and the fallback hid it. Check the live
        # page and heal it in place before the slot ends.
        healed = _audit_new_preview(config, store, record, key)
        return {
            "ok": True,
            "published": True,
            "preview": healed,
            "repo": key,
            "telegram_message_id": message_id,
            "telegram_link": record["telegram_link"],
            "telegraph_url": telegraph_url,
            "visual": visual.kind,
            "llm_used": bool(generated.get("llm_used")),
            "slot": slot,
        }

    store.event("publish_skipped", slot=slot, reason="all_candidates_rejected")
    store.save()
    return {"ok": True, "published": False, "reason": "all_candidates_rejected", "slot": slot}


def _download_record_image(record: dict[str, Any]) -> tuple[bytes, str]:
    image_url = str(record.get("image_url") or "")
    if not image_url.startswith("https://"):
        return b"", "image/png"
    try:
        data = download_bytes(image_url, max_bytes=5_000_000)
    except Exception:
        return b"", "image/png"
    lower = image_url.lower()
    if lower.endswith((".jpg", ".jpeg")):
        return data, "image/jpeg"
    if lower.endswith(".gif"):
        return data, "image/gif"
    if lower.endswith(".webp"):
        return data, "image/webp"
    return data, "image/png"


def _ensure_devto_cover(config: Config, record: dict[str, Any]) -> str:
    """Host a 1000x420 cover so dev.to's fixed fit=cover cannot cut the card.

    The Telegram/Bluesky ``image_url`` stays untouched: it is a 1200x630
    card, which is correct there. Only dev.to needs its own aspect ratio.
    """
    existing = str(record.get("devto_cover_url") or "")
    if existing.startswith("https://"):
        return existing
    data, _content_type = _download_record_image(record)
    if not data:
        return ""
    try:
        cover = build_devto_cover(data)
    except Exception as exc:  # noqa: BLE001 - fall back to the plain card
        logger.warning("dev.to cover render failed: %s", sanitize(str(exc))[:200])
        return ""
    url, _host = _host_local_image(
        config,
        cover,
        filename=_safe_image_stem(record) + "-devto-cover.png",
        content_type="image/png",
    )
    if url:
        record["devto_cover_url"] = url
    return url


def _crosspost_daily_cap() -> int:
    """How many posts a day may leave Telegram for one social platform.

    Owner 04.12: the one-a-day rule was meant to avoid blanket publishing, but
    it held back two thirds of the archive in Bluesky (58 held vs 31
    published). Three a day matches the number of project posts, and the value
    is an env switch so it can be dialled down without a code change.
    """
    raw = (os.getenv("CROSSPOST_PER_DAY") or "3").strip()
    try:
        return max(0, min(10, int(raw)))
    except ValueError:
        return 3


def process_crossposts(config: Config, store: StateStore) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    summary = {"ok": True, "processed": 0, "published": 0, "failed": 0, "dead": 0}
    clients: dict[str, Any] = {}

    def client_for(platform: str):
        if platform not in clients:
            if platform == "bluesky":
                clients[platform] = BlueskyClient(config.bluesky_handle, config.bluesky_app_password)
            elif platform == "mastodon":
                clients[platform] = MastodonClient(
                    config.mastodon_instance,
                    config.mastodon_token,
                    bot_tag=getattr(config, "mastodon_bot_tag", ""),
                    visibility=getattr(config, "mastodon_visibility", "public"),
                )
        return clients.get(platform)

    enabled = {
        "bluesky": config.feature_bluesky,
        "mastodon": config.feature_mastodon,
    }

    per_day_cap = _crosspost_daily_cap()

    def todays_ranking() -> list[str]:
        """Today's posts, best score first."""
        today = datetime.now(timezone.utc).date().isoformat()
        ranked: list[tuple[float, str]] = []
        for record_key, record in (store.data.get("published") or {}).items():
            published_at = _parse_iso(record.get("published_at"))
            if not published_at or published_at.date().isoformat() != today:
                continue
            ranked.append((float(record.get("score") or 0), str(record_key)))
        ranked.sort(reverse=True)
        return [key for _score, key in ranked]

    def published_today(platform: str) -> int:
        today = datetime.now(timezone.utc).date().isoformat()
        count = 0
        for record in (store.data.get("published") or {}).values():
            info = (record.get("crossposts") or {}).get(platform) or {}
            if info.get("status") != "published":
                continue
            at = _parse_iso(info.get("published_at"))
            if at and at.date().isoformat() == today:
                count += 1
        return count

    # Owner 04.12: one cross-post a day left 58 of 90 posts in ``held`` - the
    # rule protected Bluesky from blanket publishing, but in practice it muted
    # two thirds of the archive. The cap still exists, it is just honest about
    # the volume: three a day (the number of project posts), configurable
    # through CROSSPOST_PER_DAY, and each published post is never sent twice.
    ranked_today = todays_ranking()
    winners: dict[str, set[str]] = {}
    for platform, is_on in enabled.items():
        if not is_on:
            continue
        left = max(0, per_day_cap - published_today(platform))
        winners[platform] = set(ranked_today[:left]) if left else set()

    for key, record in list(store.data.get("published", {}).items()):
        generated = record.get("generated") or {}
        is_winner = any(
            key in winners.get(platform, set()) for platform in enabled if enabled[platform]
        )
        if not is_winner:
            # Mark the losers without downloading their image: the archive
            # grows forever and the crosspost runs every 30 minutes.
            for platform, status_info in list((record.get("crossposts") or {}).items()):
                if platform not in enabled or not enabled[platform]:
                    continue
                if status_info.get("status") in {"pending", "failed"}:
                    status_info["status"] = "held"
                    status_info["held_reason"] = "not_best_of_day"
            continue
        image_data, content_type = _download_record_image(record)
        for platform, status_info in list((record.get("crossposts") or {}).items()):
            if platform not in enabled:
                continue
            if not enabled[platform]:
                if status_info.get("status") == "pending":
                    status_info["status"] = "disabled"
                continue
            if status_info.get("status") not in {"pending", "failed"}:
                continue
            due = _parse_iso(status_info.get("due_at"))
            if due and due > now:
                continue
            summary["processed"] += 1
            try:
                client = client_for(platform)
                # Native copy per surface: limits, link placement, tags
                # and tone differ deliberately.  Private test-channel
                # t.me/c links are never used in public social copy.
                text = build_crosspost_text(platform, record, generated)
                result = client.post(
                    text,
                    url="",
                    image_data=image_data,
                    content_type=content_type,
                    image_alt=image_alt_text(record, generated),
                    idempotency_key=f"{key}:{platform}",
                )
                result_url = str(result.get("url") or "")
                status_info.update(
                    {"status": "published", "published_at": iso_now(), "url": result_url, "error": ""}
                )
                store.event("crosspost_published", repo=key, platform=platform, url=result_url)
                summary["published"] += 1
            except (requests.Timeout, requests.ConnectionError) as exc:
                # The request may have reached the platform. Retrying can
                # create a duplicate, so park it for a human instead.
                error = sanitize(f"{type(exc).__name__}: {exc}")[:400]
                status_info["status"] = "uncertain"
                status_info["error"] = error
                status_info["attempts"] = int(status_info.get("attempts") or 0) + 1
                store.add_dead_letter(
                    {
                        "repo": key,
                        "platform": platform,
                        "attempts": status_info["attempts"],
                        "error": error,
                        "created_at": iso_now(),
                        "note": "timeout: may have been published; verify before retrying",
                    }
                )
                store.event("crosspost_uncertain", repo=key, platform=platform, error=error)
                summary["failed"] += 1
                continue
            except Exception as exc:  # noqa: BLE001
                attempts = int(status_info.get("attempts") or 0) + 1
                error = sanitize(str(exc))[:400]
                status_info["attempts"] = attempts
                status_info["error"] = error
                if attempts >= 3:
                    status_info["status"] = "dead"
                    store.add_dead_letter(
                        {
                            "repo": key,
                            "platform": platform,
                            "attempts": attempts,
                            "error": error,
                            "created_at": iso_now(),
                        }
                    )
                    summary["dead"] += 1
                else:
                    status_info["status"] = "failed"
                    delay = [30, 120, 360][min(attempts - 1, 2)]
                    status_info["due_at"] = (now + timedelta(minutes=delay)).isoformat()
                store.event("crosspost_failed", repo=key, platform=platform, attempts=attempts, error=error)
                summary["failed"] += 1
    store.save()
    return summary


def _ensure_news_cover(config: Config, topic: dict[str, Any]) -> str:
    """A cover drawn for the brief itself, not letterboxed from the card.

    Owner 06.12: the brief has no single project to show, so a cropped project
    card said nothing about it. This one carries the model names - the thing a
    reader searching for the article would recognise - and the brief's date.
    """
    existing = str(topic.get("news_cover_url") or "")
    if existing.startswith("https://"):
        return existing
    try:
        cover = render_news_cover(topic)
    except Exception as exc:  # noqa: BLE001 - fall back to the project path
        logger.warning("news cover render failed: %s", sanitize(str(exc))[:200])
        return ""
    url, _host = _host_local_image(
        config,
        cover,
        filename=_safe_image_stem(topic) + "-news-cover.png",
        content_type="image/png",
    )
    if url:
        topic["news_cover_url"] = url
    return url


def _devto_duplicate_url(owned: list[dict[str, Any]], record: dict[str, Any]) -> str:
    """Find an article on the dev.to account that already covers this repo.

    ``owned`` is fetched ONCE per article run, before any expensive work.
    dev.to's own index is a cheap GET; a cover upload and a publish POST
    consume real service quota. State alone is not enough: pre-migration
    posts live on the same dev.to account but not in this repository's state,
    which is exactly how the Horizon duplicate happened.
    """
    full_name = str(record.get("full_name") or "")
    if "/" not in full_name:
        return ""
    needle = f"https://github.com/{full_name}".lower()
    for item in owned:
        blob = " ".join(
            str(item.get(k) or "") for k in ("body_markdown", "canonical_url", "title", "url")
        ).lower()
        if needle in blob:
            return str(item.get("url") or "")
    return ""


def _load_devto_index(client: DevToClient) -> list[dict[str, Any]]:
    """One cheap GET per run. A broken index must not fail the whole article."""
    try:
        return list(client.my_articles(per_page=100) or [])
    except Exception as exc:  # noqa: BLE001
        logger.warning("dev.to article index unavailable: %s", sanitize(str(exc))[:180])
        return []


def _duplicate_cached_today(record: dict[str, Any], day: str) -> bool:
    """A duplicate confirmed earlier today needs no second dev.to request."""
    info = (record.get("articles") or {}).get("devto_duplicate") or {}
    parsed = _parse_iso(info.get("checked_at"))
    return bool(parsed and parsed.date().isoformat() == day)


def _article_slot_done(store: StateStore, result: dict[str, Any]) -> None:
    """Record that the article command ran for this UTC day, whatever the verdict.

    Owner decision (2026-11-06): an honest refusal (duplicate, no candidates,
    already published) is a completed slot, not a missed one. Without this
    fact the watchdog kept dispatching ``article`` every 30 minutes on 06.11
    and escalated to a warning on every repeated attempt.
    """
    store.data.setdefault("last_runs", {})["article"] = {
        "finished_at": iso_now(),
        "reason": result.get("reason") or ("published" if result.get("published") else "done"),
        "repo": result.get("repo", ""),
        "url": result.get("url", ""),
        "published": bool(result.get("published")),
    }
    store.save()


def article_of_day(config: Config, store: StateStore) -> dict[str, Any]:
    # Owner decision (2026-11-04): one article per UTC day. The old loop
    # walked every one of today's posts and published a second article when
    # the cron ran after a manual dispatch.
    day = datetime.now(timezone.utc).date().isoformat()
    for existing in (store.data.get("published") or {}).values():
        info = (existing.get("articles") or {}).get("devto") or {}
        if not info or info.get("skipped"):
            continue
        published_at = _parse_iso(info.get("published_at"))
        if published_at and published_at.date().isoformat() == day:
            store.event("article_skipped", reason="already_published_today")
            result = {"ok": True, "published": False, "reason": "already_published_today"}
            _article_slot_done(store, result)
            return result

    # Best score first: if the top project is already covered on dev.to, fall
    # through to the next one instead of returning an honest but empty refusal.
    today = sorted(_today_records(store), key=lambda item: float(item.get("score") or 0), reverse=True)
    if not today:
        result = {"ok": True, "published": False, "reason": "no_projects_today"}
        _article_slot_done(store, result)
        return result
    if not config.feature_devto:
        result = {"ok": True, "published": False, "reason": "feature_devto_disabled"}
        _article_slot_done(store, result)
        return result

    candidates = [r for r in today if not (r.get("articles") or {}).get("devto")]
    if not candidates:
        result = {"ok": True, "published": False, "reason": "already_published"}
        _article_slot_done(store, result)
        return result

    # Cheap duplicate check FIRST, cached for today, one dev.to GET per run.
    # Never spend ImgBB cover uploads or dev.to publish quota on a repo that
    # is already covered, and never repeat the index lookup for a cached dupe.
    unchecked = [r for r in candidates if not _duplicate_cached_today(r, day)]
    client = DevToClient(config.dev_api_key) if unchecked else None
    owned = _load_devto_index(client) if client is not None else []
    duplicates: list[dict[str, str]] = []

    for record in candidates:
        key = store.repo_key(record)
        if _duplicate_cached_today(record, day):
            duplicates.append({"repo": key, "existing_url": "cached"})
            continue
        duplicate = _devto_duplicate_url(owned, record)
        if duplicate:
            store.event("article_skipped_duplicate", repo=key, existing_url=duplicate)
            record.setdefault("articles", {})["devto_duplicate"] = {
                "url": duplicate, "checked_at": iso_now(),
            }
            duplicates.append({"repo": key, "existing_url": duplicate})
            store.save()
            continue  # next-best project, not an empty return
        publisher = client or DevToClient(config.dev_api_key)
        _ensure_devto_cover(config, record)
        published = publisher.publish_article(record, record.get("generated") or {})
        record.setdefault("articles", {})["devto"] = {
            "id": published.get("id"),
            "url": published.get("url") or "",
            "published_at": iso_now(),
        }
        store.event("article_published", repo=key, platform="devto",
                    url=published.get("url") or "")
        result = {"ok": True, "published": True, "repo": key,
                  "url": published.get("url") or "",
                  "skipped_duplicates": len(duplicates)}
        _article_slot_done(store, result)
        return result

    result = {
        "ok": True, "published": False, "reason": "duplicate_repo_on_devto",
        "duplicates": len(duplicates),
        "repo": duplicates[0]["repo"] if duplicates else "",
        "existing_url": duplicates[-1]["existing_url"] if duplicates else "",
    }
    store.event("article_skipped_all_duplicates", count=len(duplicates))
    _article_slot_done(store, result)
    return result


def update_recent_article(config: Config, store: StateStore) -> dict[str, Any]:
    """Re-render and PUT the most recent dev.to article in place.

    Used when the article renderer changes: the owner sees the fix on the
    already published URL instead of a second, duplicate article.
    """
    config.require("DEV_API_KEY")
    candidates = [
        record
        for record in (store.data.get("published") or {}).values()
        if (record.get("articles") or {}).get("devto", {}).get("id")
    ]
    if not candidates:
        return {"ok": True, "updated": 0, "reason": "no_devto_articles"}
    record = max(candidates, key=lambda item: str(item.get("published_at") or ""))
    key = store.repo_key(record)
    info = record["articles"]["devto"]
    client = DevToClient(config.dev_api_key)
    try:
        owned = client.my_articles()
    except Exception as exc:  # noqa: BLE001 - diagnostics must not kill the update
        logger.warning("dev.to article list unavailable: %s", sanitize(str(exc))[:200])
        owned = []
    article_id, id_source = client.resolve_article_id(
        owned, str(info.get("url") or ""), info.get("id") or 0
    )
    _ensure_devto_cover(config, record)
    try:
        result = client.update_article(
            article_id, record, record.get("generated") or {}
        )
        action = "updated"
    except PlatformError as exc:
        # The article can disappear (moderation, manual deletion, a stale
        # id). A 404 must not strand the fix: publish one fresh, correctly
        # formatted article instead of failing or duplicating a live post.
        if "404" not in str(exc):
            raise
        result = client.publish_article(record, record.get("generated") or {})
        action = "created"
    info["id"] = result.get("id") or info.get("id")
    info["updated_at"] = iso_now()
    info["url"] = str(result.get("url") or info.get("url") or "")
    store.event(
        "article_updated" if action == "updated" else "article_recreated",
        repo=key, url=info["url"],
    )
    store.save()
    return {
        "ok": True, "updated": 1 if action == "updated" else 0,
        "created": 1 if action == "created" else 0,
        "action": action, "repo": key, "url": info["url"],
        "owned_articles": len(owned), "id_source": id_source,
    }


def refresh_article_descriptions(
    config: Config, store: StateStore, ids: str = ""
) -> dict[str, Any]:
    """Repair the meta description of already published dev.to articles.

    Until 08.12 the snippet was whatever dev.to scraped from paragraph one, so
    live articles are indexed as "TL;DR: ...". Only the description field is
    sent; titles, covers and bodies keep the owner's manual edits.
    """
    config.require("DEV_API_KEY")
    raw = [part.strip() for part in re.split(r"[\s,]+", str(ids or "")) if part.strip()]
    for value in raw:
        if not re.fullmatch(r"\d{1,12}", value):
            raise ValueError(f"invalid dev.to article id: {value!r}")
    client = DevToClient(config.dev_api_key)
    articles = [
        item for item in client.my_articles(per_page=1000)
        if item.get("id") and (item.get("published") or item.get("published_at"))
    ]
    if raw:
        articles = [item for item in articles if str(item["id"]) in raw]
    updated: list[int] = []
    failed: list[dict[str, Any]] = []
    unchanged = 0
    for item in articles:
        article_id = item["id"]
        current = " ".join(str(item.get("description") or "").split())
        wanted = news_article_description(str(item.get("body_markdown") or ""))
        if not wanted or wanted == current:
            unchanged += 1
            continue
        try:
            client.set_description(article_id, wanted)
        except PlatformError as exc:
            failed.append({"id": article_id, "error": sanitize(str(exc))[:200]})
            continue
        updated.append(int(article_id))
        time.sleep(0.4)  # dev.to throttles bursts of writes
    store.event("devto_descriptions_refreshed", updated=len(updated), failed=len(failed))
    store.save()
    return {
        "ok": not failed, "checked": len(articles), "updated": len(updated),
        "unchanged": unchanged, "failed": failed, "ids": updated,
    }


def unseries_articles(config: Config, store: StateStore, ids: str = "") -> dict[str, Any]:
    """Detach dev.to articles from the retired legacy series.

    The owner wants independent posts, not a daily growing series. Explicit
    ids cover legacy articles from the pre-migration account; ids recorded in
    state are added automatically. PUT with ``series: None`` is idempotent.
    """
    config.require("DEV_API_KEY")
    raw = [part.strip() for part in re.split(r"[\s,]+", str(ids or "")) if part.strip()]
    known = [
        str(info.get("id"))
        for record in (store.data.get("published") or {}).values()
        for info in [(record.get("articles") or {}).get("devto") or {}]
        if info.get("id")
    ]
    targets: list[str] = []
    for value in raw + known:
        if not re.fullmatch(r"\d{1,12}", value):
            raise ValueError(f"invalid dev.to article id: {value!r}")
        if value not in targets:
            targets.append(value)
    client = DevToClient(config.dev_api_key)
    cleared: list[str] = []
    skipped: list[str] = []
    for article_id in targets:
        try:
            client.clear_series(article_id)
            cleared.append(article_id)
        except PlatformError as exc:
            if "404" not in str(exc):
                raise
            skipped.append(article_id)
    store.event("devto_series_cleared", ids=cleared, cleared=len(cleared))
    store.save()
    return {"ok": True, "cleared": len(cleared), "ids": cleared, "missing": skipped}


def remove_devto_articles(config: Config, store: StateStore, ids: str = "") -> dict[str, Any]:
    """Remove legacy duplicate articles from the dev.to account.

    Owner decision (2026-11-04): delete the older of the two Horizon
    articles. An id that is still referenced by our state is protected:
    the live pipeline must never lose the article it links to.
    """
    config.require("DEV_API_KEY")
    raw = [part.strip() for part in re.split(r"[\s,]+", str(ids or "")) if part.strip()]
    protected = {
        str(info.get("id"))
        for record in (store.data.get("published") or {}).values()
        for info in [(record.get("articles") or {}).get("devto") or {}]
        if info.get("id")
    }
    targets: list[str] = []
    blocked: list[str] = []
    for value in raw:
        if not re.fullmatch(r"\d{1,12}", value):
            raise ValueError(f"invalid dev.to article id: {value!r}")
        if value in protected:
            blocked.append(value)
        elif value not in targets:
            targets.append(value)
    client = DevToClient(config.dev_api_key)
    removed: list[dict[str, str]] = []
    missing: list[str] = []
    for article_id in targets:
        try:
            how = client.remove_article(article_id)
            removed.append({"id": article_id, "action": how})
        except PlatformError as exc:
            if "404" not in str(exc):
                raise
            missing.append(article_id)
    store.event("devto_articles_removed", ids=[item["id"] for item in removed], blocked=blocked)
    store.save()
    return {"ok": True, "removed": removed, "missing": missing, "blocked": blocked}


# Owner 10.11: GitHub delivered the "18 19 * * *" AI Brief schedule almost
# seven hours late (02:10 UTC instead of 19:18 UTC), so the brief went out at
# 05:11 Minsk with yesterday's 48-hour material. The cron string, cadence and
# UTC-day boundary stay untouched; a too-early run simply refuses to publish
# and leaves no marker, so the 19:18 cron / 20:00 watchdog can still run.
NEWS_EARLIEST_HOUR_UTC = 19

# Owner 14.12: A/B on the brief's slot, two weeks (14.12-28.12). Half of the
# day's views arrive before the evening: by 21:48Z the brief is the fourth post
# of the day and collects leftovers (146 views against 175 for the 01:13Z
# chair), and its own numbers fell from 176 to 133. Moving the brief to 12:48Z
# puts it in front of the US morning chair instead of behind it, with a clean
# 2 h 25 min gap. Measurement after the window: views of the brief itself
# (news_topics.views_at_24h), the brief against the same day's project posts,
# and the views of the 15:13Z chair it now precedes.
BRIEF_LATE_SLOT_HOUR = 21
BRIEF_EARLY_SLOT_HOUR = 12


def brief_early_slot() -> bool:
    """The A/B switch: BRIEF_EARLY_SLOT=true moves the brief to 12:48Z."""
    return (os.getenv("BRIEF_EARLY_SLOT") or "").strip().lower() in {"1", "true", "yes", "on"}


def brief_slot_hour() -> int:
    """One place that decides when the brief is due.

    Every clock (GitHub cron, the Cloudflare worker, the watchdog, a manual
    dispatch) reads this, so the chair cannot be "off" for one of them only -
    that is the 06.12 lesson from the midday chair.
    """
    return BRIEF_EARLY_SLOT_HOUR if brief_early_slot() else BRIEF_LATE_SLOT_HOUR


def _news_slot_open(now: datetime | None = None) -> bool:
    """Refuse a brief that would go out before its chair opens.

    Late mode keeps the 10.11 barrier (>=19Z): a cron delivered at 02:10 must
    never publish yesterday's material. Early mode opens at 12Z, so the same
    guard protects the A/B instead of blocking it.
    """
    moment = now or datetime.now(timezone.utc)
    earliest = BRIEF_EARLY_SLOT_HOUR if brief_early_slot() else NEWS_EARLIEST_HOUR_UTC
    return moment.hour >= earliest


# Owner 11.11: the standing rule is ZERO corporate / IPO / S-1 / policy
# stories in the AI Brief. Gemini is now told to omit them; this is the
# deterministic second barrier. A concrete tool or integration story stays.
_CORPORATE_STORY_STATUSES = frozenset({"official_document"})


def _drop_corporate_stories(brief: dict[str, Any]) -> int:
    dropped = 0
    kept: list[Any] = []
    for story in brief.get("stories") or []:
        if isinstance(story, dict) and str(story.get("status") or "").strip().lower() in _CORPORATE_STORY_STATUSES:
            dropped += 1
            continue
        kept.append(story)
    if dropped:
        brief["stories"] = kept
    return dropped


def news_command(
    config: Config,
    store: StateStore,
    *,
    force: bool = False,
    refresh: bool = False,
) -> dict[str, Any]:
    """Owner decision (2026-11-04): ONE brief per newest video, as a DIGEST.

    Freshness (today or yesterday), no duplicate video/topic, Gemini cuts
    every sponsor read, extracts ALL model stories with exact technical
    names, and the post carries no source attribution.

    ``refresh`` regenerates the newest brief and EDITS the already published
    channel message in place. Improving a weak post must never create a
    duplicate of the same video.
    """
    if not config.feature_ai_brief and not force:
        return {"ok": True, "published": False, "reason": "feature_ai_brief_disabled"}
    # One brief per UTC day. A minute-accurate external dispatcher and a
    # delayed GitHub schedule can deliver the same slot twice; never post
    # twice. ``refresh`` deliberately bypasses this (it edits in place).
    if not refresh:
        today = datetime.now(timezone.utc).date().isoformat()
        if any(
            str(item.get("published_at") or "").startswith(today)
            for item in (store.data.get("news_topics") or [])
        ):
            store.event("news_skipped", reason="news_already_published")
            store.data.setdefault("last_runs", {})["news"] = {
                "finished_at": iso_now(), "reason": "already_published",
            }
            store.save()
            return {"ok": True, "published": False, "reason": "news_already_published"}
    config.require("TELEGRAM_BOT_TOKEN", "GEMINI_API_KEY")
    chat_id = config.telegram_chat_id
    # Owner decision 2026-11-07: full replacement of the YouTube round-up.
    # FEATURE_TELEGRAM_DISCOVERY=false is the rollback switch; everything
    # else about slots, UTC day boundary and the 3-post limit is untouched.
    # Legacy/rollback configs without the new flag keep the old path.
    use_telegram = bool(getattr(config, "feature_telegram_discovery", False))
    material: dict[str, Any] = {}
    if use_telegram:
        try:
            material = build_digest_material(
                exclude_keys=recent_cluster_keys(store)
            )
        except Exception as exc:  # noqa: BLE001
            reason = sanitize(str(exc))[:300]
            store.event("news_skipped", reason="source_unavailable", error=reason)
            store.save()
            alert_owner(config, "AI Brief: каналы недоступны", reason)
            logger.warning("AI Brief channel source unavailable; skipping: %s", reason)
            return {"ok": True, "published": False, "reason": "source_unavailable", "error": reason}
    # Owner decision (2026-11-05): the AI Brief's YouTube video never had
    # capacity problems. Keep the original plain client: no shared TPM
    # budget, no 70 s heavy-call gap, no spare-model fallback.
    client = GeminiClient(config.Gemini_api_key, config.Gemini_model,
                          daily_cap=GeminiDailyCap(store))
    telegram = TelegramClient(config.telegram_bot_token)
    if not use_telegram:
        try:
            entries = fetch_worldofai_entries()
        except NewsSourceError as exc:
            reason = sanitize(str(exc))[:300]
            store.event("news_skipped", reason="source_unavailable", error=reason)
            store.save()
            alert_owner(config, "AI Brief: источник недоступен", reason)
            logger.warning("AI Brief source unavailable; skipping: %s", reason)
            return {"ok": True, "published": False, "reason": "source_unavailable", "error": reason}

    cutoff = datetime.now(timezone.utc) - timedelta(days=14)
    seen_video_ids: set[str] = set()
    recent_topic_keys: set[str] = set()
    topics = store.data.get("news_topics") or []
    for item in topics:
        if item.get("video_id"):
            seen_video_ids.add(str(item["video_id"]))
        published = _parse_iso(item.get("published_at"))
        if item.get("topic_key") and published and published >= cutoff:
            recent_topic_keys.add(str(item["topic_key"]))

    # A refresh deliberately bypasses deduplication; freshness still applies.
    if use_telegram:
        entry = material["entry"]
        if not material["clusters"] and not material["rumours"]:
            store.event("news_skipped", reason="not_a_digest", entries=0)
            store.save()
            return {"ok": True, "published": False, "reason": "not_a_digest", "stories": 0}
    else:
        entry, skip_reason = select_latest_news_entry(
            entries,
            set() if refresh else seen_video_ids,
            set() if refresh else recent_topic_keys,
        )
        if entry is None:
            store.event("news_skipped", reason=skip_reason, entries=len(entries))
            store.save()
            return {"ok": True, "published": False, "reason": skip_reason, "entries": len(entries)}

    existing: dict[str, Any] | None = None
    if refresh:
        existing = next(
            (
                item
                for item in topics
                if isinstance(item, dict)
                and str(item.get("video_id")) == str(entry.get("video_id"))
            ),
            None,
        )

    if use_telegram:
        primary = material["primary"]
        try:
            brief = synthesize_brief_telegram(
                entry, primary, client, rumours=material["rumours"]
            )
        except Exception as exc:  # noqa: BLE001
            skip = _transient_gemini_skip(store, exc, event="news_skipped",
                                          reason=BRIEF_GEMINI_SKIP, slot="news")
            if skip is None:
                raise
            return skip
        video_input = False
    else:
        primary = {}
        for url in extract_primary_urls(entry):
            primary = fetch_primary_text(url) or {}
            if primary:
                break
        try:
            try:
                brief = synthesize_brief(entry, primary, client, use_video=True)
                video_input = True
            except Exception as exc:  # noqa: BLE001
                logger.warning("Gemini YouTube input failed; retrying text-only: %s", type(exc).__name__)
                brief = synthesize_brief(entry, primary, client, use_video=False)
                video_input = False
        except Exception as exc:  # noqa: BLE001
            skip = _transient_gemini_skip(store, exc, event="news_skipped",
                                          reason=BRIEF_GEMINI_SKIP, slot="news")
            if skip is None:
                raise
            return skip
    # Owner 11.11: zero corporate / IPO / S-1 / policy stories in the brief.
    # A refresh edits an already published post and is left untouched.
    if not refresh:
        dropped_corporate = _drop_corporate_stories(brief)
        if dropped_corporate:
            store.event("corporate_stories_dropped", count=dropped_corporate)
    # Owner 08.11, second duplicate incident: the 48-hour discovery window
    # overlaps a daily brief, so yesterday's rumours must not be reprinted
    # today. Same-day keys are ignored so `news --refresh` stays intact.
    brief["unconfirmed_claims"] = [
        claim for claim in filter_recent_rumours(
            store, brief.get("unconfirmed_claims")
        )
        if is_rumour_relevant(claim)
    ]
    # Owner 10.11: never reprint a story. Discovery already excluded recent
    # cluster keys; this second barrier removes any reworded story Gemini
    # rebuilt from a differently-keyed source. A refresh edits in place and is
    # deliberately allowed through.
    removed_count = 0
    if not refresh:
        ratio = duplicate_story_ratio(store, brief.get("stories") or [])
        original_count = len(brief_stories(brief))
        fresh_stories, removed = filter_repeated_stories(
            store, brief.get("stories") or []
        )
        removed_count = removed
        brief["stories"] = fresh_stories
        if removed:
            store.event("news_stories_deduplicated", removed=removed,
                        duplicate_ratio=round(ratio, 2))
        if len(brief_stories(brief)) < 2 and removed:
            # Only intercede when the memory actually removed stories. A
            # plain one-story digest must still reach the original guard.
            # A one-story digest was already rejected before this feature;
            # keep that honest reason instead of re-labelling it a duplicate.
            reason = "not_a_digest" if original_count < 2 else "duplicate_digest"
            store.event("news_skipped", reason=reason,
                        removed=removed, duplicate_ratio=round(ratio, 2))
            store.save()
            return {"ok": True, "published": False, "reason": reason,
                    "removed": removed, "duplicate_ratio": round(ratio, 2)}
    if not brief.get("eligible"):
        reason = str(brief.get("rejection_reason") or "gemini_ineligible")[:80]
        store.event("news_skipped", reason=reason, video_id=entry.get("video_id"))
        store.save()
        return {"ok": True, "published": False, "reason": reason}

    names = brief_model_names(brief)
    stories = brief_stories(brief)
    # The exact failure the owner reported on 04.11.2026: a 33-minute
    # round-up compressed into one policy story. A brief with a single
    # story is not a digest; do not publish it at all.
    if len(stories) < 2:
        store.event("news_skipped", reason="not_a_digest", video_id=entry.get("video_id"))
        store.save()
        return {"ok": True, "published": False, "reason": "not_a_digest", "stories": len(stories)}

    # Owner decision (2026-11-07): the companion dev.to article is a FULL
    # Gemini-written long read, generated once here and stored in state.
    # A failed companion must never kill the Telegram brief.
    article_title = ""
    article_markdown = ""
    if use_telegram:
        try:
            generated_article = synthesize_news_article(brief, client)
            article_title = generated_article["article_title"]
            article_markdown = generated_article["article_markdown"]
            store.event(
                "news_article_generated",
                words=len(article_markdown.split()),
                title=article_title[:120],
            )
        except Exception as exc:  # noqa: BLE001 - a stub is worse than no article
            logger.warning(
                "AI Brief companion article generation failed: %s", type(exc).__name__
            )
            store.event("news_article_generation_failed", error=type(exc).__name__)

    topic_key = re.sub(r"[^a-z0-9]+", "-", str(brief.get("topic_key") or "").lower()).strip("-")
    # No YouTube link preview: it would attribute the source, which the
    # owner explicitly does not want. Only our own card is ever attached.
    preview_url = ""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            # The card uses the HOOK, not the dry summary, and knows how
            # many stories it represents (owner feedback 04.11.2026).
            standfirst = card_benefit_line(brief)
            card_fn = render_ai_brief_card_v5 if use_telegram else render_ai_brief_card
            card_kwargs: dict[str, Any] = {
                "stories": len(stories),
                # Owner 08.11: the supporting lines must carry concrete
                # facts, not a description of our own process.
                # Owner 07.12: a brief around one model left this line empty.
                "subhead": brief_card_inside(brief),
                # Numbers, not the same model names twice (owner 08.11).
                "facts_line": "  ·  ".join(brief_number_facts(brief)[:3]),
                "date_label": datetime.now(timezone.utc).strftime("%d %b %Y").upper(),
            }
            if use_telegram:
                card_kwargs["rumours"] = len(material.get("rumours") or [])
            card_path = card_fn(
                str(brief.get("headline") or "AI model watch"),
                standfirst,
                card_identifier(brief, standfirst),
                Path(tmp) / "ai-brief.png",
                **card_kwargs,
            )
            uploaded, _hosted_by = _host_local_image(
                config, card_path.read_bytes(), filename=card_path.name
            )
            if uploaded:
                preview_url = uploaded
    except Exception as exc:  # noqa: BLE001
        logger.warning("AI Brief Glass Aurora card failed; sending text only: %s", type(exc).__name__)

    text = format_ai_brief_digest(brief) if use_telegram else format_ai_brief(brief)
    edited = False
    message_id: Any = None
    old_message_id = int((existing or {}).get("telegram_message_id") or 0)
    if refresh and old_message_id:
        try:
            result = telegram.edit_text(chat_id, old_message_id, text, preview_url=preview_url)
            message_id = int(result.get("message_id") or old_message_id)
            edited = True
        except Exception as exc:  # noqa: BLE001
            logger.warning("AI Brief in-place edit failed; post left intact: %s", type(exc).__name__)
            return {
                "ok": False,
                "published": False,
                "reason": "edit_failed",
                "error": type(exc).__name__,
            }
    else:
        sent = telegram.send_text(chat_id, text, preview_url=preview_url)
        message_id = sent.get("message_id")
        unpin_linked_discussion(config, telegram, channel_chat_id=chat_id)

    record = {
        "video_id": entry.get("video_id"),
        "topic_key": topic_key,
        "headline": brief.get("headline") or "",
        "official_url": brief.get("official_url") or "",
        "video_url": entry.get("url") or "",
        "published_at": iso_now(),
        "telegram_message_id": message_id,
        "image_url": preview_url,
        "post_text": text,
        "narrative_hook": str(brief.get("narrative_hook") or brief.get("hook") or ""),
        "Gemini_video_input": video_input,
        "stories": len(stories),
        "models": names[:12],
        "statuses": [
            str(item.get("status") or "") for item in (brief.get("stories") or []) if isinstance(item, dict)
        ][:12],
    }
    if use_telegram:
        # Structured brief is kept so the article slot can rebuild the markdown
        # once if the first generation failed; no raw channel text is stored.
        record.update(
            {
                "article_title": article_title,
                "article_markdown": article_markdown,
                "brief": {
                    "headline": brief.get("headline") or "",
                    "hook": brief.get("hook") or "",
                    # 09.12: the card line the model wrote was never stored, so
                    # its quality could not be reviewed after publication.
                    "card_hook": brief.get("card_hook") or "",
                    "card_hook_raw": brief.get("card_hook_raw") or "",
                    "card_hook_alt": brief.get("card_hook_alt") or "",
                    "card_hook_alt_raw": brief.get("card_hook_alt_raw") or "",
                    "narrative_hook": brief.get("narrative_hook") or "",
                    "summary": brief.get("summary") or "",
                    "why_devs": brief.get("why_devs") or "",
                    "discussion_question": brief.get("discussion_question") or "",
                    "models": names[:12],
                    "stories": stories,
                    "unconfirmed_claims": [
                        str(item) for item in (brief.get("unconfirmed_claims") or [])[:3]
                    ],
                },
            }
        )
    remember_rumours(store, brief.get("unconfirmed_claims"))
    remember_brief(
        store,
        [c.get("key") for c in (material.get("clusters") or [])]
        + [str(k) for k in (material.get("rumour_keys") or [])],
        brief.get("stories") or [],
    )
    if existing is not None:
        existing.update(record)
    else:
        store.data.setdefault("news_topics", []).append(record)
    store.data.setdefault("last_runs", {})["news"] = {
        "finished_at": iso_now(),
        "telegram_message_id": message_id,
        "reason": "refreshed" if edited else "published",
    }
    if not preview_url:
        # Owner 04.12: an invisible failure - the brief itself is fine, the
        # picture is missing. Recorded so it can be repaired in place by
        # ``brief-preview-fix`` instead of waiting for a complaint.
        store.event(
            "brief_without_image",
            message_id=message_id,
            reason="card_host_unavailable",
        )
    store.event(
        "ai_brief_republished" if edited else "ai_brief_published",
        video_id=entry.get("video_id"),
        topic=topic_key,
        official_url=record["official_url"],
        Gemini_video_input=video_input,
        stories=len(stories),
        models=len(names),
    )
    store.save()
    return {
        "ok": True,
        "published": True,
        "edited": edited,
        "headline": record["headline"],
        "telegram_message_id": message_id,
        "Gemini_video_input": video_input,
        "sourced": bool(brief.get("sourced")),
        "video_id": record["video_id"],
        "stories": len(stories),
        "stories_removed": removed_count,
        "models": len(names),
    }


def weekly_guard(store: StateStore, name: str, *, now: datetime | None = None) -> dict[str, Any] | None:
    """Refuse a SECOND weekly post/poll in the same UTC ISO week.

    Owner 08.11: weekly slots must be recoverable by the watchdog without
    ever producing a duplicate digest, poll or owner report. A marker is
    written ONLY after the real side effect succeeded.
    """
    marker = (store.data.get("last_runs") or {}).get(name) or {}
    if str(marker.get("week") or "") == iso_week_key(now):
        return {"ok": True, "published": False, "reason": f"{name}_already_done"}
    return None


def mark_weekly(store: StateStore, name: str, *, now: datetime | None = None, **extra: Any) -> None:
    """Record a successful weekly run. Caller still owns ``store.save()``."""
    last_runs = store.data.setdefault("last_runs", {})
    last_runs[name] = {
        "week": iso_week_key(now), "finished_at": iso_now(), **extra,
    }


def mark_daily(store: StateStore, name: str, *, now: datetime | None = None,
               **extra: Any) -> None:
    """Owner 12.11: proof a daily idempotent slot REALLY finished.

    ``watchdog._has_run()`` reads ``last_runs[name].finished_at``. A command
    that only returned HTTP 204 (or never got a runner at all) writes nothing,
    so the watchdog can dispatch it again. Caller still owns ``store.save()``.
    """
    moment = now or datetime.now(timezone.utc)
    last_runs = store.data.setdefault("last_runs", {})
    last_runs[name] = {
        "finished_at": moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        **extra,
    }


LEGACY_POLL_LINE = "🗳️ Vote in the poll below: which one deserves Project of the Week?"


def poll_decides_line(spec: dict[str, Any]) -> str:
    """One human line in the digest explaining what the vote actually decides."""
    decides = str(spec.get("decides") or "what we publish next")
    return "🗳️ " + decides[:1].upper() + decides[1:] + " — vote below, it shapes next week's picks."


def digest_hashtags(records: list[dict[str, Any]], limit: int = 4) -> str:
    """Discovery tags for the weekly digest.

    Owner 24.11: every post type carried tags except the Sunday Top 5 - the
    one post the channel asks readers to forward. The tags are derived from
    what the week actually contained (the two most common languages), so the
    digest is findable by "rust" or "python" and not just by the channel name.
    """
    from .formatter import _hashtags  # one tagifier, one set of rules

    tags = ["#opensource"]
    counts: Counter[str] = Counter()
    for record in records:
        for language in (record.get("language"),):
            text = str(language or "").strip()
            if text:
                counts[text] += 1
    for language, _count in counts.most_common(2):
        tags.extend(_hashtags({"language": language}, limit=2).split())
    tags.append("#weekly")
    unique: list[str] = []
    for tag in tags:
        if tag and tag.lower() not in {t.lower() for t in unique}:
            unique.append(tag)
    return " ".join(unique[:limit])


def digest_text(records: list[dict[str, Any]], *, poll_line: str = LEGACY_POLL_LINE) -> str:
    """The Sunday post text. Shared by the publisher and the in-place card fix.

    Owner 08.11: poll results go ONLY to the owner report. They are
    deliberately not a parameter here, so a digest post can never leak them.
    """
    lines = ["📰 <b>The Open Source Daily — Top 5 of the Week</b>", ""]
    for index, record in enumerate(records, 1):
        name = html.escape(str(record.get("name") or record.get("full_name") or "Project"))
        link = public_telegram_link(record) or str(record.get("url") or "")
        title = f'<a href="{html.escape(link, quote=True)}">{name}</a>' if link.startswith("https://") else name
        generated = record.get("generated") or {}
        hook = html.escape(str(generated.get("hook") or record.get("description") or "")[:220])
        try:
            stars = f" ⭐ {int(record.get('stars') or 0):,}".replace(",", " ")
        except (TypeError, ValueError):
            stars = ""
        lines.append(f"{index}. <b>{title}</b>")
        detail = " — ".join(part for part in [stars.strip(), hook] if part)
        if detail:
            lines.append(f"   {detail}")
        lines.append("")
    lines += [
        "──────────────",
        "↗️ <b>Forward this Top 5</b> to a teammate who should see it.",
        poll_line,
        '📣 <a href="https://t.me/GitHub_Open_Source"><b>@GitHub_Open_Source</b></a> — daily open-source picks',
        "",
        CHANNEL_TAG_DIVIDER,
        digest_hashtags(records),
    ]
    return "\n".join(lines)


def digest_command(config: Config, store: StateStore) -> dict[str, Any]:
    guard = weekly_guard(store, "digest")
    if guard:
        return guard
    config.require("TELEGRAM_BOT_TOKEN")
    chat_id = config.telegram_chat_id
    records = sorted(_recent_records(store, days=7), key=lambda item: float(item.get("score") or 0), reverse=True)[:5]
    if not records:
        return {"ok": True, "published": False, "reason": "no_records"}
    telegram = TelegramClient(config.telegram_bot_token)
    image_url = ""
    with tempfile.TemporaryDirectory() as tmp:
        path = render_digest_card(records, Path(tmp) / "sunday-digest.png")
        image_url, _hosted_by = _host_local_image(
            config, path.read_bytes(), filename=path.name
        )
    gemini = (GeminiClient(config.Gemini_api_key, config.Gemini_model,
                           daily_cap=GeminiDailyCap(store))
              if config.Gemini_api_key else None)
    spec = build_week_poll(store, client=gemini)
    poll_line = poll_decides_line(spec)
    # The previous poll's verdict stays private: it appears in report_command
    # (owner only), never in the public channel post.
    text = digest_text(records, poll_line=poll_line)
    sent = telegram.send_text(chat_id, text, preview_url=image_url)
    unpin_linked_discussion(config, telegram, channel_chat_id=chat_id)
    poll = None
    try:
        poll = polls.send_week_poll(
            telegram,
            chat_id,
            spec["question"],
            spec["options"],
            hours=polls.DEFAULT_WEEK_POLL_HOURS,
        )
        store.data["active_poll"] = {
            # state.json is public: never store the private test-channel id.
            # close_poll_command resolves the real chat from the config.
            "chat_id": chat_id if config.is_main_target else "test",
            "message_id": (poll or {}).get("message_id"),
            "question": spec["question"],
            "type": spec["type"], "axis": spec["axis"],
            "option_keys": spec["option_keys"],
            "option_map": spec["option_map"],
            "option_topics": spec["option_topics"],
            "clusters": spec["clusters"],
            "simplified": spec["simplified"],
            "gemini_fallback": spec["gemini_fallback"],
            "post_text": text,
            "repos": spec["option_map"],
            "opened_at": iso_now(),
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("Digest poll failed: %s", sanitize(str(exc))[:200])
    if poll:
        unpin_linked_discussion(config, telegram, channel_chat_id=chat_id)
    store.event(
        "digest_published",
        telegram_message_id=sent.get("message_id"),
        poll_message_id=(poll or {}).get("message_id"),
        repos=[record.get("full_name") for record in records],
        poll_type=spec["type"], gemini_fallback=spec["gemini_fallback"],
    )
    mark_weekly(
        store, "digest",
        telegram_message_id=sent.get("message_id"),
        poll_message_id=(poll or {}).get("message_id"),
        poll_type=spec["type"], gemini_fallback=spec["gemini_fallback"],
    )
    store.save()
    return {"ok": True, "published": True, "telegram_message_id": sent.get("message_id"), "count": len(records)}


def poll_preview_command(config: Config, store: StateStore) -> dict[str, Any]:
    """Dry run: show the poll this week's data would produce. Publishes nothing."""
    gemini = (GeminiClient(config.Gemini_api_key, config.Gemini_model,
                           daily_cap=GeminiDailyCap(store))
              if config.Gemini_api_key else None)
    spec = build_week_poll(store, client=gemini)
    return {"ok": True, "published": False, **spec}


def poll_replace_command(config: Config, store: StateStore) -> dict[str, Any]:
    """Owner 08.11: replace TODAY's already-published poll with the adaptive one.

    Telegram cannot edit a poll's question or options after sending - only
    stopPoll exists. So the honest replacement is: archive the old tally,
    delete the old message, send the new poll, and edit the digest post's
    single "what this poll decides" line in place. The digest card and its
    comments survive; no second digest post is created.
    """
    config.require("TELEGRAM_BOT_TOKEN")
    chat_id = config.telegram_chat_id
    old = dict(store.data.get("active_poll") or {})
    old_id = int(old.get("message_id") or 0)
    if not old_id:
        return {"ok": True, "reason": "no_active_poll"}
    telegram = TelegramClient(config.telegram_bot_token)
    poll_chat_id = old.get("chat_id") or chat_id
    if poll_chat_id == "test":
        poll_chat_id = chat_id

    # 1. Keep the 5 votes already cast: stopPoll returns the official tally.
    tally: dict[str, Any] = {}
    try:
        tally = polls.close_poll(telegram, poll_chat_id, old_id)
    except Exception as exc:  # noqa: BLE001 - archive is best effort
        logger.warning("poll replace: old tally unavailable: %s", type(exc).__name__)

    # 2. Remove the old poll. If deletion is denied, publish NOTHING rather
    #    than leaving two competing polls in the channel.
    try:
        telegram.api("deleteMessage", {"chat_id": chat_id, "message_id": old_id})
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "delete_failed", "error": type(exc).__name__}

    # 3. Build and send the adaptive poll.
    gemini = (GeminiClient(config.Gemini_api_key, config.Gemini_model,
                           daily_cap=GeminiDailyCap(store))
              if config.Gemini_api_key else None)
    spec = build_week_poll(store, client=gemini)
    new_poll = polls.send_week_poll(
        telegram, chat_id, spec["question"], spec["options"],
        hours=polls.DEFAULT_WEEK_POLL_HOURS,
    )
    new_id = int((new_poll or {}).get("message_id") or 0)
    if not new_id:
        return {"ok": False, "reason": "send_failed"}
    unpin_linked_discussion(config, telegram, channel_chat_id=chat_id)

    # 4. Fix the digest post: only the poll line changes, the star card stays.
    last_runs = store.data.setdefault("last_runs", {})
    marker = last_runs.get("digest") or {}
    digest_id = int(marker.get("telegram_message_id") or 0)
    text = ""
    edited = False
    if digest_id:
        by_name = {str(r.get("full_name")): r for r in store.published_records()}
        records = [by_name[name] for name in (old.get("repos") or {}).values()
                   if name in by_name]
        if records:
            text = digest_text(records, poll_line=poll_decides_line(spec))
            try:
                telegram.edit_text(chat_id, digest_id, text,
                                   preview_url=str(marker.get("image_url") or ""))
                marker["post_text"] = text
                edited = True
            except Exception as exc:  # noqa: BLE001
                logger.warning("poll replace: digest edit failed: %s", type(exc).__name__)

    # 5. Archive the old result, then point everything at the new poll.
    store.data.setdefault("poll_history", []).append({
        "closed_at": iso_now(),
        "question": tally.get("question") or old.get("question") or "",
        "total_voters": tally.get("total_voters") or 0,
        "type": "legacy", "axis": "", "replaced": True,
        "profile_result": "Archived when the poll was replaced by the adaptive format.",
        "options": tally.get("options") or [],
    })
    store.data["active_poll"] = {
        "chat_id": chat_id if config.is_main_target else "test",
        "message_id": new_id,
        "question": spec["question"],
        "type": spec["type"], "axis": spec["axis"],
        "option_keys": spec["option_keys"], "option_map": spec["option_map"],
        "option_topics": spec["option_topics"], "clusters": spec["clusters"],
        "families": spec.get("families") or [],
        "simplified": spec["simplified"], "gemini_fallback": spec["gemini_fallback"],
        "post_text": text, "repos": spec["option_map"],
        "replaced_from": old_id, "opened_at": iso_now(),
    }
    if marker:
        marker["poll_message_id"] = new_id
        marker["poll_type"] = spec["type"]
    store.event("poll_replaced", old_message_id=old_id, new_message_id=new_id,
                archived_votes=tally.get("total_voters") or 0,
                poll_type=spec["type"], digest_edited=edited)
    store.save()
    return {"ok": True, "old_message_id": old_id, "new_message_id": new_id,
            "archived_votes": tally.get("total_voters") or 0,
            "poll_type": spec["type"], "question": spec["question"],
            "options": spec["options"], "digest_edited": edited,
            "gemini_fallback": spec["gemini_fallback"]}


def digest_card_fix_command(config: Config, store: StateStore) -> dict[str, Any]:
    """Owner 08.11: replace the LIVE Sunday card (views -> stars) in place.

    Edits the existing message via editMessageText with a freshly hosted
    image URL. No new post, no second poll, no change to the text or comments.
    """
    last_runs = store.data.setdefault("last_runs", {})
    marker = last_runs.get("digest") or {}
    message_id = int(marker.get("telegram_message_id") or 0)
    if not message_id:
        return {"ok": True, "reason": "no_digest_post"}
    records = sorted(_recent_records(store, days=7),
                     key=lambda item: float(item.get("score") or 0), reverse=True)[:5]
    if not records:
        return {"ok": True, "reason": "no_records"}
    config.require("TELEGRAM_BOT_TOKEN")
    with tempfile.TemporaryDirectory() as tmp:
        path = render_digest_card(records, Path(tmp) / "sunday-digest-stars.png")
        image_url, _hosted_by = _host_local_image(
            config, path.read_bytes(), filename=path.name
        )
    if not image_url:
        return {"ok": False, "reason": "upload_failed"}
    TelegramClient(config.telegram_bot_token).edit_text(
        config.telegram_chat_id, message_id,
        str(marker.get("post_text") or "") or digest_text(records),
        preview_url=image_url,
    )
    marker["image_url"] = image_url
    marker["card_metric"] = "stars"
    store.event("digest_card_replaced", message_id=message_id, image_url=image_url)
    store.save()
    return {"ok": True, "edited": True, "message_id": message_id,
            "image_url": image_url, "count": len(records)}


def _channel_handle(config: Config) -> str:
    """Public handle usable by the embed widget, or ``""``.

    The widget can only read *public* channels. A private test channel has
    ids that collide with the main channel's post numbers, so measuring a
    test-channel post against the main channel would attach somebody else's
    views to our record. Refusing to measure is the only safe answer.
    """
    if not config.is_main_target:
        return ""
    raw = str(config.telegram_main_channel_id or "").strip().lstrip("@")
    if raw.startswith("-") or raw.isdigit():
        return "GitHub_Open_Source"
    return raw


def _measure_brief_views(store: StateStore, channel: str, *, now: datetime | None = None,
                         limit: int = 4) -> int:
    """Owner 04.12 (item C): the AI Brief was the one post with no measurement.

    A brief is a fourth post a day, and nothing said whether it earns its place:
    ``metrics_command`` deliberately skips briefs because they carry no
    repository to rank. The numbers still matter for the schedule question, so
    they are written into ``news_topics`` - away from the value model, which
    keeps reading ``published`` only.
    """
    topics = [t for t in (store.data.get("news_topics") or []) if isinstance(t, dict)]
    recent = [t for t in topics if int(t.get("telegram_message_id") or 0)]
    recent.sort(key=lambda t: str(t.get("published_at") or ""), reverse=True)
    updated = 0
    for record in recent[:limit]:
        stats = insights.fetch_post_stats(channel, int(record["telegram_message_id"]))
        if not stats.get("ok"):
            continue
        age = round(insights.age_hours(record.get("published_at"), now), 1)
        history = record.setdefault("views_history", [])
        history.append({"at": stats["fetched_at"], "views": stats["views"],
                        "reactions": stats.get("reactions", 0)})
        del history[:-8]
        record["views"] = stats["views"]
        record["reactions"] = stats.get("reactions", 0)
        record["views_age_hours"] = age
        record["views_at_24h"] = round(insights.views_at_reference(stats["views"], age))
        if 24.0 <= age <= 36.0 and not record.get("views_measured_24h"):
            record["views_measured_24h"] = stats["views"]
            record["views_measured_24h_age"] = age
        updated += 1
    return updated


def metrics_command(config: Config, store: StateStore, *, limit: int = 12,
                     now: datetime | None = None,
                     marker: str = "metrics") -> dict[str, Any]:
    """Read views for recent posts from the public widget (no credentials).

    Telegram gives nobody a client-side session here, so this is the only
    free way to know whether a card worked. Runs are idempotent. Owner 12.11:
    a daily marker lets the watchdog recover a snapshot GitHub never started
    (11.11 20:23Z was ``startup_failure``, no runner, no marker, no retry).

    Owner 24.11: a second pass at 02:23Z exists only so that every post is
    *measured* once inside the 24-36 h window. One pass a day at 20:23Z missed
    the whole evening: the 01:13 post was 43 h old at the next reading and the
    21:48/22:23 posts were 22 h - a projection, never a measurement. The night
    pass writes its own marker so the watchdog still owns the 20:23 chair.
    """
    moment = now or datetime.now(timezone.utc)
    channel = _channel_handle(config)
    if not channel:
        mark_daily(store, marker, now=moment, reason="channel_not_public",
                   checked=0, updated=0)
        store.event("metrics_skipped", reason="channel_not_public")
        store.save()
        return {
            "ok": True,
            "checked": 0,
            "updated": 0,
            "channel": "",
            "reason": "channel_not_public",
            "note": "Views are only readable for public channels; the test channel stays unmeasured.",
        }
    # Project picks only. AI Briefs live in news_topics and are deliberately
    # excluded: a brief is a news item with no project to rank, so a high or
    # low view count there says nothing about which repositories to pick.
    # Mixing them in would drag the value model towards whatever news
    # happened to be loud that week.
    records = sorted(
        (r for r in store.published_records() if r.get("telegram_message_id")),
        key=lambda r: str(r.get("published_at") or ""),
        reverse=True,
    )[:limit]
    updated = 0
    for record in records:
        stats = insights.fetch_post_stats(channel, int(record["telegram_message_id"]))
        if not stats.get("ok"):
            continue
        history = record.setdefault("views_history", [])
        history.append({"at": stats["fetched_at"], "views": stats["views"], "reactions": stats.get("reactions", 0)})
        del history[:-8]  # keep the last eight samples per post
        record["views"] = stats["views"]
        record["reactions"] = stats.get("reactions", 0)
        record["views_age_hours"] = round(insights.age_hours(record.get("published_at")), 1)
        record["views_at_24h"] = round(
            insights.views_at_reference(stats["views"], record["views_age_hours"])
        )
        # Owner 24.11: comparing slots needs the SAME post measured at the same
        # age. The extrapolated value above is kept for the value model, but a
        # snapshot taken in the 24-36 h window is the number the schedule
        # questions are answered from - it is a measurement, not a projection.
        age = float(record["views_age_hours"])
        if 24.0 <= age <= 36.0 and not record.get("views_measured_24h"):
            record["views_measured_24h"] = stats["views"]
            record["views_measured_24h_age"] = round(age, 1)
        record["value_score"] = insights.value_score(record, median_views=insights.median_views(store.published_records()))
        updated += 1
    briefs_updated = _measure_brief_views(store, channel, now=moment)
    store.event(
        "metrics_collected",
        posts=len(records),
        updated=updated,
        briefs=briefs_updated,
        channel=channel,
    )
    # Owner 04.12 (item B): while the views snapshot runs, read the surfaces
    # outside Telegram too. One sample a day is enough for a weekly delta, and
    # the evening pass owns it so the night pass stays a pure Telegram read.
    if marker == "metrics":
        try:
            platform_stats.collect(config, store, now=moment)
        except Exception as exc:  # noqa: BLE001 - a report must not fail on this
            logger.warning("external stats failed: %s", sanitize(str(exc))[:160])
            store.event("external_stats_failed", error=sanitize(str(exc))[:160])
    # Proof only when a measurement actually landed. A run that saw posts but
    # updated none is a transient fetch failure: leave the slot recoverable
    # instead of writing a false "done" marker.
    if updated or not records:
        mark_daily(store, marker, now=moment,
                   reason="measured" if updated else "no_posts",
                   checked=len(records), updated=updated)
    store.save()
    return {"ok": True, "checked": len(records), "updated": updated, "channel": channel}


def close_poll_command(config: Config, store: StateStore) -> dict[str, Any]:
    """Close this week's poll and store the tally — the raw taste signal."""
    guard = weekly_guard(store, "poll-close")
    if guard:
        return guard
    config.require("TELEGRAM_BOT_TOKEN")
    poll = store.data.get("active_poll") or {}
    if not poll.get("message_id"):
        # Nothing to close, but the slot is honestly handled: do not let the
        # watchdog dispatch it every 30 minutes until midnight.
        mark_weekly(store, "poll-close", reason="no_active_poll")
        store.save()
        return {"ok": True, "closed": False, "reason": "no_active_poll"}
    telegram = TelegramClient(config.telegram_bot_token)
    try:
        poll_chat_id = poll.get("chat_id")
        if not poll_chat_id or poll_chat_id == "test":
            poll_chat_id = config.telegram_chat_id
        tally = polls.close_poll(telegram, poll_chat_id, int(poll["message_id"]))
    except Exception as exc:  # noqa: BLE001
        reason = sanitize(str(exc))[:200]
        logger.warning("stopPoll failed: %s", reason)
        if _poll_already_closed(reason):
            # Telegram auto-closed the poll before our cron arrived. Retrying
            # can NEVER produce a tally, and ok=False made five watchdog ticks
            # plus the late Thursday cron fail and email the owner on 12.11.
            # Finish the weekly slot honestly: no invented votes, no duplicate
            # alert, no retries. The longer 120 h lifetime prevents a repeat.
            store.event("poll_close_skipped", reason=POLL_ALREADY_CLOSED, error=reason)
            mark_weekly(store, "poll-close", reason=POLL_ALREADY_CLOSED)
            store.data["active_poll"] = {}
            store.save()
            return {"ok": True, "closed": False, "reason": POLL_ALREADY_CLOSED}
        return {"ok": False, "closed": False, "reason": "stop_poll_failed"}
    keys = list(poll.get("option_keys") or [])
    entries = []
    for index, option in enumerate(tally.get("options") or []):
        entries.append(
            {
                "label": option["text"],
                "votes": option["votes"],
                "share": option["share"],
                "key": keys[index] if index < len(keys) else "",
                "repo": (poll.get("repos") or {}).get(option["text"], ""),
            }
        )
    profile = record_poll_result(store, tally, poll)
    store.data.setdefault("poll_history", []).append(
        {
            "closed_at": iso_now(),
            "question": tally.get("question") or poll.get("question") or "",
            "total_voters": tally.get("total_voters") or 0,
            "type": poll.get("type") or "",
            "axis": poll.get("axis") or "",
            "low_confidence": bool(profile.get("legacy")) or int(tally.get("total_voters") or 0) < 8,
            "profile_result": profile.get("result") or "",
            "options": entries,
        }
    )
    winner = polls.winner({"options": entries})
    store.data["active_poll"] = {}
    # The verdict is not only a profile nudge any more: it becomes a dated
    # promise that the winning topic is really covered within a week.
    obligation = build_obligation(
        {"options": [{"text": entry["label"], "votes": entry["votes"]} for entry in entries]},
        poll,
    )
    if obligation:
        store.data["poll_obligation"] = obligation
        if obligation.get("status") == "open":
            store.event(
                "poll_obligation_opened",
                kind=obligation.get("kind"),
                winner=obligation.get("winner_label") or "",
                terms=(obligation.get("topics") or []) + (obligation.get("keywords") or []),
                due_at=obligation.get("due_at") or "",
                tied=bool(obligation.get("tied")),
            )
    store.event("poll_closed", total_voters=tally.get("total_voters"), winner=(winner or {}).get("label"),
                poll_type=poll.get("type") or "", profile_result=profile.get("result") or "")
    mark_weekly(store, "poll-close", total_voters=tally.get("total_voters"))
    store.save()
    return {"ok": True, "closed": True, "winner": winner, "options": entries,
            "total_voters": tally.get("total_voters"), "poll_type": poll.get("type") or "",
            "profile_result": profile.get("result") or "", "legacy": bool(profile.get("legacy"))}


def learn_command(config: Config, store: StateStore) -> dict[str, Any]:
    """Turn measured performance into deterministic ranking multipliers.

    Deliberately simple and reviewable: for each language and topic we
    compare the median value score of posts that had it against the overall
    median, clamp the multiplier to 0.85..1.15, and write it to state so
    the next selection can use it. No model, no hidden weights.
    """
    guard = weekly_guard(store, "learn")
    if guard:
        return guard
    records = [r for r in store.published_records() if r.get("views") is not None]
    # 5 posts is not a sample: with the observed spread (sd≈8 on a median of
    # 49) five posts give a ±14% confidence interval, wider than any effect
    # we could act on. The floor is 20 measured posts.
    if len(records) < insights.MIN_MEASURED_POSTS:
        return {
            "ok": True,
            "learned": False,
            "reason": "not_enough_samples",
            "samples": len(records),
            "needed": insights.MIN_MEASURED_POSTS,
        }
    overall = insights.median_views(records)
    for record in records:
        # Recompute from views so `learn` works even if the daily metrics run
        # missed a day; age normalisation is applied inside the score.
        record["value_score"] = insights.value_score(record, median_views=overall)
    scores = sorted(float(r["value_score"]) for r in records)
    median_score = scores[len(scores) // 2]

    def multiplier(groups: list[str]) -> float:
        if not groups:
            return 1.0
        selected = [float(r["value_score"]) for r in records if set(groups) & set(r.get("_groups") or [])]
        # A group needs its own sample, not three posts that happen to share
        # a topic. Below the floor the honest multiplier is 1.0 (no opinion).
        if len(selected) < insights.MIN_GROUP_POSTS:
            return 1.0
        selected.sort()
        local = selected[len(selected) // 2]
        return round(max(0.85, min(1.15, 1.0 + (local - median_score) / max(median_score, 1.0) * 0.5)), 3)

    for record in records:
        record["_groups"] = [str(record.get("language") or "").lower()] + [
            str(t).lower() for t in (record.get("topics") or [])
        ]
    languages = {lang for r in records for lang in [str(r.get("language") or "").lower()] if lang}
    topics = {str(t).lower() for r in records for t in (r.get("topics") or [])}
    model = {
        "updated_at": iso_now(),
        "samples": len(records),
        "median_score": round(median_score, 2),
        "language_multipliers": {lang: multiplier([lang]) for lang in sorted(languages)},
        "topic_multipliers": {topic: multiplier([topic]) for topic in sorted(topics)},
    }
    for record in records:
        record.pop("_groups", None)
    store.data["value_model"] = model
    store.event("value_model_updated", samples=model["samples"], median=model["median_score"])
    mark_weekly(store, "learn", samples=model["samples"])
    store.save()
    return {"ok": True, "learned": True, **model}


def facebook_handoff_command(config: Config, store: StateStore, *, limit: int = 1,
                              now: datetime | None = None) -> dict[str, Any]:
    """Queue Facebook posts for make.com by appending rows to a spreadsheet.

    This is the bridge to the chain that already works: Google service
    account → Sheet → make.com → Page. v6 supplies the rows; make.com keeps
    owning the publish, retries and scheduling.

    Rows are only appended when ``FEATURE_SHEETS_HANDOFF`` is on and both
    Sheets settings exist. Everything is logged, and a Sheets outage never
    stops the Telegram pipeline. Owner 12.11: a per-UTC-day marker makes a
    second trigger (late GitHub cron, watchdog recovery) a harmless no-op, so
    the handoff can leave the unpunctual native cron without doubling a Sheet
    row. Facebook stays ENABLED; Make/Sheet/webhook are untouched.
    """
    from .content_adapters import build_Facebook_text, facebook_media_url
    from .sheets import append_rows, row_for

    moment = now or datetime.now(timezone.utc)
    today = moment.date().isoformat()
    last_runs = store.data.setdefault("last_runs", {})
    marker = last_runs.get("facebook-handoff") or {}
    # ``nothing_pending`` stays retryable: a project published later in the
    # same UTC day must still reach the Sheet. Any other outcome is final.
    if (str(marker.get("finished_at") or "").startswith(today)
            and marker.get("reason") != "nothing_pending"):
        return {"ok": True, "queued": 0, "reason": "already_done"}

    if not config.feature_sheets_handoff:
        return {"ok": True, "queued": 0, "reason": "feature_disabled"}

    # The handoff takes the best post of the day, not the oldest. The old
    # implementation sorted by published_at ascending and queued the first
    # row, so the best project of the day could be skipped for days.
    candidates: list[tuple[float, dict[str, Any]]] = []
    for record in store.published_records():
        if (record.get("crossposts") or {}).get("facebook_sheet", {}).get("status") == "queued":
            continue
        published_at = _parse_iso(record.get("published_at"))
        if not published_at or published_at.date().isoformat() != today:
            continue
        candidates.append((float(record.get("score") or 0), record))
    if not candidates:
        mark_daily(store, "facebook-handoff", now=moment,
                   reason="nothing_pending", queued=0)
        store.save()
        return {"ok": True, "queued": 0, "reason": "nothing_pending"}
    candidates.sort(key=lambda item: item[0], reverse=True)
    selected = [record for _, record in candidates[:limit]]
    rows = []
    for record in selected:
        generated = record.get("generated") or {}
        text = build_Facebook_text(record, generated)
        rows.append(row_for(record, text, media_url=facebook_media_url(record)))
    result = append_rows(
        config.sheets_spreadsheet_id,
        rows,
        credentials_json=config.sheets_credentials_json,
        range_name=config.sheets_range,
    )
    if not result.get("ok"):
        store.event("facebook_handoff_failed", error=result.get("error"), rows=len(rows))
        store.save()
        return {"ok": False, "queued": 0, "error": result.get("error")}

    for record in selected:
        crossposts = record.setdefault("crossposts", {})
        crossposts["facebook_sheet"] = {"status": "queued", "at": iso_now(), "via": "make.com"}
    store.event("facebook_handoff_queued", rows=len(rows), range=result.get("range", ""))
    mark_daily(store, "facebook-handoff", now=moment, reason="queued",
               queued=len(rows))
    store.save()
    return {"ok": True, "queued": len(rows), "range": result.get("range", ""), "projects": [r.get("full_name") for r in selected]}


def _brief_metric_line(store: StateStore) -> str:
    """One line comparing the AI Brief with the project posts, age-normalised.

    A brief has no repository, so it never enters the value model, but the
    weekly report must still answer "does the fourth post of the day work?".
    """
    topics = [t for t in (store.data.get("news_topics") or [])
              if isinstance(t, dict) and t.get("views_at_24h")]
    if not topics:
        return ""
    brief_views = statistics.median(float(t["views_at_24h"]) for t in topics)
    posts = [float(r["views_at_24h"]) for r in store.published_records() if r.get("views_at_24h")]
    if not posts:
        return f"AI Brief: median views@24h <b>{brief_views:.0f}</b> ({len(topics)} briefs)"
    post_views = statistics.median(posts)
    verdict = "above" if brief_views >= post_views else "below"
    return (f"AI Brief: median views@24h <b>{brief_views:.0f}</b> vs projects "
            f"<b>{post_views:.0f}</b> — {verdict} the feed "
            f"({len(topics)} briefs / {len(posts)} posts)")


def report_command(config: Config, store: StateStore, *,
                   now: datetime | None = None) -> dict[str, Any]:
    guard = weekly_guard(store, "report")
    if guard:
        return guard
    records = _recent_records(store, days=7)
    top = sorted(records, key=lambda item: float(item.get("score") or 0), reverse=True)[:3]
    languages = Counter(str(record.get("language") or "Unknown") for record in records)
    sources = Counter(source for record in records for source in (record.get("sources") or []))
    lines = [
        "<b>GitHub Open Source v6 — weekly report</b>",
        "",
        f"Projects published (7d): <b>{len(records)}</b>",
        f"Queued now: <b>{len(store.data.get('queue') or [])}</b>",
        f"Dead letters: <b>{len(store.data.get('dead_letters') or [])}</b>",
        f"AI Briefs recorded: <b>{len(store.data.get('news_topics') or [])}</b>",
    ]
    # Owner 08.11: the poll verdict belongs in this private report only.
    audience = store.data.get("audience_profile") or {}
    if audience.get("last_result"):
        lines += ["", f"Audience poll: {html.escape(str(audience['last_result']))}"]
    # Owner 23.11: the report must also say whether the promise was kept.
    promise = store.data.get("poll_obligation") or {}
    # 26.11: the clock is injectable, so a report about a promise can be
    # written about the week that promise belonged to instead of about today.
    promise_status = obligation_state(promise, now=now)
    if promise_status == "open":
        lines.append(
            "Poll promise: <b>open</b> until "
            f"{html.escape(str(promise.get('due_at') or '')[:10])} — "
            f"{html.escape(str(promise.get('winner_label') or '')[:60])}"
        )
    elif promise_status == "fulfilled":
        lines.append(
            "Poll promise: <b>kept</b> — "
            f"{html.escape(str(promise.get('fulfilled_repo') or ''))} "
            f"({html.escape(str(promise.get('fulfilled_at') or '')[:10])})"
        )
    elif promise_status == "expired":
        lines.append(
            "Poll promise: <b>not kept</b> — no project matching "
            f"“{html.escape(str(promise.get('winner_label') or '')[:60])}” was published "
            "before the deadline"
        )
    if top:
        lines += ["", "<b>Top by editorial score</b>"]
        for index, record in enumerate(top, 1):
            lines.append(
                f"{index}. {html.escape(str(record.get('name') or record.get('full_name') or ''))} — {float(record.get('score') or 0):.1f}"
            )
    if languages:
        lines += ["", "<b>Languages</b>: " + ", ".join(f"{k} {v}" for k, v in languages.most_common(6))]
    if sources:
        lines.append("<b>Sources</b>: " + ", ".join(f"{k} {v}" for k, v in sources.most_common(6)))
    # Owner 11.11: no more guessing. The private report states whether the
    # external clock is being second-guessed by late GitHub crons, whether a
    # brief was honestly skipped, how the new de-dup filter behaves on real
    # briefs, and whether the polls carry enough votes to be a signal.
    from .polls_design import MIN_SIGNAL_VOTES  # noqa: PLC0415
    health = store.data.get("schedule_health") or {}
    days = sorted(k for k in health if len(k) == 10 and k[4:5] == "-")[-7:]
    late = sum(int((health[d] or {}).get("late_ignored") or 0) for d in days)
    skips = [f"{d}: {html.escape(str((health[d] or {}).get('skipped_brief')))}"
             for d in days if (health[d] or {}).get("skipped_brief")]
    lines += ["", "<b>Schedule health (7d)</b>",
              f"Late GitHub crons ignored: <b>{late}</b>",
              "Skipped AI Briefs: " + ("; ".join(skips) if skips else "none")]
    stats = [x for x in (store.data.get("brief_dedup_stats") or []) if isinstance(x, dict)]
    if stats:
        removed = sum(int(x.get("removed") or 0) for x in stats)
        avg = sum(float(x.get("ratio") or 0) for x in stats) / len(stats)
        lines.append(f"AI Brief de-dup: {len(stats)} run(s), {removed} old stories removed, "
                     f"mean duplicate ratio {avg:.2f}")
    else:
        lines.append("AI Brief de-dup: no brief has passed the new filter yet")
    # Owner 15.11: one fixed, age-normalised success metric. Private report
    # only - never a public post, never a raw view counter.
    metric = insights.daily_view_metric(store.published_records())
    if metric["per_post"] is not None and metric["daily_sum"] is not None:
        lines += ["", "<b>Audience metric (last 7 days)</b>",
                  f"Views@24h per post: <b>{metric['per_post']:.0f}</b>; "
                  f"sum per day: <b>{metric['daily_sum']:.0f}</b> "
                  f"({metric['days']} days, {metric['posts']} posts)"]
        if (metric["previous_per_post"] is not None
                and metric["previous_daily_sum"] is not None
                and metric["per_post_change"] is not None
                and metric["daily_sum_change"] is not None):
            lines.append(
                f"Previous 7 days: {metric['previous_per_post']:.0f} / "
                f"{metric['previous_daily_sum']:.0f} → "
                f"<b>{html.escape(metric['verdict'])}</b> "
                f"({metric['per_post_change']:+.0f}% per post, "
                f"{metric['daily_sum_change']:+.0f}% per day)"
            )
        else:
            lines.append("Previous 7 days: not enough history to compare")
    else:
        lines += ["", "Audience metric: no measured posts yet"]
    # Owner 04.12 (items B and C): what the AI Brief actually does, and what
    # the surfaces outside Telegram actually bring. Both are measurements, not
    # opinions - the report says "no data" when there is none.
    try:
        brief_line = _brief_metric_line(store)
        if brief_line:
            lines += ["", brief_line]
        lines += platform_stats.report_lines(store, now=now)
    except Exception as exc:  # noqa: BLE001 - a report must still go out
        logger.warning("measurement block failed: %s", sanitize(str(exc))[:160])
    history = store.data.get("poll_history") or []
    last_poll = history[-1] if history and isinstance(history[-1], dict) else {}
    votes = sum(int(o.get("votes") or 0) for o in (last_poll.get("options") or [])
                if isinstance(o, dict))
    profile = store.data.get("audience_profile") or {}
    if votes < MIN_SIGNAL_VOTES or not profile.get("type_history"):
        lines.append(f"Audience poll: <b>insufficient signal</b> ({votes}/{MIN_SIGNAL_VOTES} votes); "
                     "adaptive type ranking not applied")
    text = "\n".join(lines)
    sent = None
    if config.telegram_bot_token and config.telegram_owner_chat_id:
        sent = TelegramClient(config.telegram_bot_token).send_owner(config.telegram_owner_chat_id, text)
    store.event("weekly_report", sent=bool(sent), projects_7d=len(records))
    mark_weekly(store, "report", sent=bool(sent), projects_7d=len(records))
    store.save()
    return {"ok": True, "sent": bool(sent), "projects_7d": len(records), "text": text}


CHANNEL_DESCRIPTION = (
    "Open-source projects from GitHub, picked by hand daily: new repositories, "
    "self-hosted tools, AI agents, CLI utilities and developer libraries — with "
    "an honest verdict on each. Programming news, trending repos and dev tools "
    "for developers, in English. \N{ROCKET}"
)


def channel_description_command(config: Config, store: StateStore, text: str = "") -> dict[str, Any]:
    """Owner 04.12: put the words people search for into the channel bio.

    Telegram indexes the channel title and description for channel search,
    and 42 % of our subscribers arrive from search. The title stays as it is -
    it is the exact phrase and it is already quoted across the internet - but
    the bio mentioned neither "open-source" as a phrase, nor "self-hosted",
    "AI" or "CLI". Telegram allows 255 characters here, so the text is packed
    on purpose; it is stored in the repository, not edited by hand, so the
    live bio always has a reviewable source.
    """
    config.require("TELEGRAM_BOT_TOKEN")
    description = " ".join(str(text or CHANNEL_DESCRIPTION).split())
    if len(description) > 255:
        return {"ok": False, "reason": "too_long", "length": len(description)}
    telegram = TelegramClient(config.telegram_bot_token)
    chat_id = config.telegram_chat_id
    before = ""
    try:
        chat = telegram.api("getChat", {"chat_id": chat_id})
        if isinstance(chat, dict):
            before = str(chat.get("description") or "")
    except Exception as exc:  # noqa: BLE001 - the write is what matters
        logger.warning("getChat failed before the description update: %s", sanitize(str(exc))[:160])
    if before.strip() == description:
        return {"ok": True, "changed": False, "reason": "already_current", "length": len(description)}
    telegram.api("setChatDescription", {"chat_id": chat_id, "description": description})
    store.event("channel_description_updated", length=len(description))
    return {
        "ok": True,
        "changed": True,
        "length": len(description),
        "description": description,
        "previous": before,
    }


def brief_preview_fix_command(config: Config, store: StateStore, *,
                              force: bool = False) -> dict[str, Any]:
    """Owner 04.12: "посмотри в брифе не вышло фото".

    The 03.12 AI Brief went out as plain text: ImgBB answered with a non-JSON
    error page, every retry failed, and the Telegraph fallback produced no
    usable URL, so ``preview_url`` was empty and Telegram had nothing to show.
    The post is live and its text is stored, so the card is rendered again and
    the *same* message is edited with the preview - no duplicate post, no lost
    comments, no new Telegraph page.

    Telegram cannot turn a text message into a photo message, but it does
    re-fetch a link preview on edit, which is exactly what this does.
    """
    config.require("TELEGRAM_BOT_TOKEN")
    topics = [t for t in (store.data.get("news_topics") or []) if isinstance(t, dict)]
    live = [t for t in topics if int(t.get("telegram_message_id") or 0) and t.get("post_text")]
    if not live:
        return {"ok": True, "fixed": 0, "reason": "no_live_briefs"}
    live.sort(key=lambda item: str(item.get("published_at") or ""))
    broken = [t for t in live if not str(t.get("image_url") or "").startswith("https://")]
    if force:
        # Owner 07.12: the card's design changed, and a post with a working
        # picture is exactly the one that needs the new one. `force` re-renders
        # the newest brief in place; the message id, text and comments stay.
        record = live[-1]
    elif broken:
        record = broken[-1]
    else:
        return {"ok": True, "fixed": 0, "reason": "every_brief_has_an_image"}
    brief = record.get("brief") if isinstance(record.get("brief"), dict) else {}
    if not brief:
        return {"ok": False, "reason": "no_brief_payload",
                "message_id": record.get("telegram_message_id")}
    names = [str(name) for name in (brief.get("models") or record.get("models") or [])]
    names = [name for name in names if name in brief_covered_names(brief)] or names
    stories = brief.get("stories") or []
    try:
        published = _parse_iso(record.get("published_at")) or datetime.now(timezone.utc)
        date_label = published.strftime("%d %b %Y").upper()
        with tempfile.TemporaryDirectory() as tmp:
            benefit = card_benefit_line(brief)
            card_path = render_ai_brief_card_v5(
                str(brief.get("headline") or record.get("headline") or "AI model watch"),
                benefit,
                " · ".join([card_identifier(brief, benefit)] if card_identifier(brief, benefit) else names[:2]),
                Path(tmp) / "ai-brief.png",
                stories=len(stories),
                subhead=brief_card_inside(brief),
                facts_line="  ·  ".join(brief_number_facts(brief)[:3]),
                date_label=date_label,
            )
            hosted, hosted_by = _host_local_image(
                config, card_path.read_bytes(), filename=card_path.name
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("brief preview fix failed to render: %s", sanitize(str(exc))[:200])
        return {"ok": False, "reason": "render_failed", "error": type(exc).__name__}
    if not hosted:
        return {"ok": False, "reason": "host_failed",
                "message_id": record.get("telegram_message_id")}

    telegram = TelegramClient(config.telegram_bot_token)
    chat_id = config.telegram_chat_id
    message_id = int(record.get("telegram_message_id") or 0)
    telegram.edit_text(chat_id, message_id, str(record.get("post_text") or ""), preview_url=hosted)
    record["image_url"] = hosted
    store.event(
        "brief_preview_fixed",
        message_id=message_id,
        hosted_by=hosted_by,
        published_at=record.get("published_at"),
    )
    store.save()
    return {
        "ok": True, "fixed": 1, "message_id": message_id,
        "hosted_by": hosted_by, "url": hosted,
        "published_at": record.get("published_at"),
    }


def public_preview_missing(link: str, message_id: int) -> bool | None:
    """True when the live post shows no picture at all. None when unknown.

    Telegram decides on its own whether to unfold a link preview, and it can
    drop one that was explicitly requested. The only way to know what the
    reader sees is the public page: a post with a preview carries either
    ``tgme_widget_message_link_preview`` or ``tgme_widget_message_photo_wrap``.
    Read-only and best-effort: an unavailable page answers None, never False.
    """
    link = str(link or "")
    if not message_id or "t.me/" not in link or "/c/" in link:
        return None
    channel = link.split("t.me/", 1)[1].split("/")[0].strip()
    if not channel:
        return None
    url = f"https://t.me/s/{channel}/{message_id}?embed=1&mode=tme"
    try:
        response = requests.get(
            url, timeout=20, headers={"User-Agent": "Mozilla/5.0 (compatible; ghos-v6)"}
        )
        if response.status_code != 200:
            return None
        page = response.text
    except Exception as exc:  # noqa: BLE001 - best effort only
        logger.warning("preview check failed: %s", type(exc).__name__)
        return None
    marker = f'data-post="{channel}/{message_id}"'
    start = page.find(marker)
    if start < 0:
        return None
    segment = page[start:]
    nxt = segment.find('data-post="', len(marker))
    if nxt > 0:
        segment = segment[:nxt]
    if "tgme_widget_message_link_preview" in segment:
        return False
    if "tgme_widget_message_photo_wrap" in segment:
        return False
    if "tgme_widget_message_text" not in segment:
        return None  # the page has not rendered the body yet
    return True


def _preview_audit_enabled() -> bool:
    """Off by default so tests and local runs never touch the network."""
    return os.environ.get("GHOS_LIVE_PREVIEW_AUDIT", "0") == "1"


#: How long Telegram needs to render a fresh post's preview on the public page.
#: Checking at once reported "missing" for the post that had just been sent -
#: 3728, 16.12 15:14 - and the repair then failed the whole slot with
#: "message is not modified". A repair must never be able to fail a publish.
_PREVIEW_SETTLE_SECONDS = 45


def _audit_new_preview(
    config: Config, store: StateStore, record: dict[str, Any], repo: str
) -> str:
    """Verify the post just published and heal a dropped preview once.

    Never raises: the post is already live, so a failed check is a note in the
    event log, not a red run that hides the publish.
    """
    if not _preview_audit_enabled():
        return "not_checked"
    message_id = int(record.get("telegram_message_id") or 0)
    link = str(record.get("telegram_link") or "")
    try:
        state: bool | None = None
        for pause in (_PREVIEW_SETTLE_SECONDS, 20):
            time.sleep(pause)
            state = public_preview_missing(link, message_id)
            if state is not None:
                break
        if state is None:
            store.event("preview_unverified", repo=repo, message_id=message_id)
            return "unverified"
        if not state:
            return "present"
        store.event("preview_missing", repo=repo, message_id=message_id)
        try:
            result = preview_fix_command(config, store, repo=repo)
        except Exception as exc:  # noqa: BLE001 - the post stays as it is
            error = sanitize(str(exc))[:200]
            if "not modified" in error.lower():
                # Telegram had the picture all along; the page simply lagged.
                store.event("preview_present_late", repo=repo, message_id=message_id)
                return "present"
            store.event(
                "preview_heal_failed", repo=repo, message_id=message_id, error=error
            )
            return "failed"
        healed = bool(result.get("ok"))
        name = "preview_healed" if healed else "preview_heal_failed"
        store.event(name, repo=repo, message_id=message_id, reason=result.get("reason") or "")
        return "healed" if healed else "missing"
    except Exception as exc:  # noqa: BLE001 - never fail a publish over a check
        logger.warning("preview audit skipped: %s", sanitize(str(exc))[:200])
        store.event(
            "preview_check_failed", repo=repo, message_id=message_id,
            error=sanitize(str(exc))[:200],
        )
        return "error"


def preview_audit_command(config: Config, store: StateStore, limit: int = 8) -> dict[str, Any]:
    """Sweep the newest live posts and restore any preview Telegram dropped.

    Owner 16.12: two posts (3714 flectar/mail, 3724 lewisorton/tailremote) were
    published without a picture and nobody knew. This command is the manual
    version of the check that now runs at the end of every publish slot.
    """
    config.require("TELEGRAM_BOT_TOKEN")
    published = store.data.get("published") or {}
    records = sorted(
        ((key, value) for key, value in published.items() if isinstance(value, dict)),
        key=lambda item: str(item[1].get("published_at") or ""),
        reverse=True,
    )[: max(1, int(limit))]
    present = healed = failed = unverified = 0
    for key, record in records:
        message_id = int(record.get("telegram_message_id") or 0)
        state = public_preview_missing(str(record.get("telegram_link") or ""), message_id)
        if state is None:
            unverified += 1
            continue
        if not state:
            present += 1
            continue
        result = preview_fix_command(config, store, repo=key)
        if result.get("ok"):
            healed += 1
            store.event("preview_healed", repo=key, message_id=message_id)
        else:
            failed += 1
            store.event(
                "preview_heal_failed", repo=key, message_id=message_id,
                reason=result.get("reason") or "",
            )
    store.save()
    return {
        "ok": True,
        "checked": len(records),
        "present": present,
        "healed": healed,
        "failed": failed,
        "unverified": unverified,
    }


def preview_fix_command(config: Config, store: StateStore, repo: str = "") -> dict[str, Any]:
    """Owner 19.11: replace a blank/broken preview of a LIVE project post.

    Post 3618 (microsoft/TokenEconomizer) went out with a completely white
    card: the README opens with an animated GIF whose first frames are a
    blank intro, and that frame became the preview. This command re-picks
    the visual with the current quality checks (blank frames are rejected
    now), hosts the new image and edits the existing Telegram message in
    place. No duplicate post, no new Telegraph page, no state reset.
    """
    config.require("TELEGRAM_BOT_TOKEN")
    wanted = str(repo or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9_.-]+/[a-z0-9_.-]+", wanted):
        return {"ok": False, "reason": "bad_repo", "repo": str(repo or "")}
    published = store.data.get("published") or {}
    key = next((k for k in published if k.lower() == wanted), "")
    if not key:
        return {"ok": False, "reason": "not_published", "repo": wanted}
    record = published[key]
    message_id = int(record.get("telegram_message_id") or 0)
    chat_id = record.get("telegram_chat_id") or config.telegram_chat_id
    if not message_id or not chat_id:
        return {"ok": False, "reason": "no_live_post", "repo": key}

    generated = record.get("generated") or {}
    visual = choose_visual(record, generated)
    if visual.kind == "opengraph" or not visual.data:
        return {"ok": False, "reason": "no_image_candidate", "repo": key, "kind": visual.kind}
    hosted, hosted_by = _host_local_image(
        config,
        shrink_for_web_preview(visual.data),
        filename=_safe_image_stem(record)
        + ("-readme-preview.jpg" if visual.kind == "readme" else "-preview.jpg"),
        content_type="image/jpeg",
    )
    if not hosted:
        return {"ok": False, "reason": "host_failed", "repo": key}

    # Rebuild the exact post text from the stored record; only the preview
    # URL changes. editMessageText has no "preview only" mode.
    format_input = dict(record)
    format_input.update(
        {
            "hook": generated.get("hook"),
            "readme_summary": generated.get("summary"),
            "primary_use_case": generated.get("summary"),
            "key_features": generated.get("key_features"),
            "who_for": generated.get("who_for"),
            "why_now": generated.get("why_now"),
            "verdict": generated.get("verdict"),
            "quick_start": generated.get("quick_start"),
            "discussion_question": generated.get("discussion_question"),
            "category": generated.get("category") or record.get("category"),
            "is_dual_use": record.get("is_dual_use"),
            "scene": generated.get("scene"),
            "tension": generated.get("tension"),
            "turn": generated.get("turn"),
        }
    )
    text_html = format_project_post(format_input, telegraph_url=str(record.get("telegraph_url") or ""))
    telegram = TelegramClient(config.telegram_bot_token)
    telegram.edit_text(chat_id, message_id, text_html, preview_url=hosted)

    old_url = str(record.get("image_url") or "")
    record["image_url"] = hosted
    record["visual_host"] = hosted_by
    record["visual_kind"] = visual.kind
    record["updated_at"] = iso_now()
    store.event(
        "preview_fixed", repo=key, kind=visual.kind, host=hosted_by,
        old=old_url, url=hosted,
    )
    store.save()
    return {
        "ok": True, "repo": key, "kind": visual.kind, "host": hosted_by,
        "old_url": old_url, "new_url": hosted,
    }


_SPAM_RE = re.compile(
    r"(crypto giveaway|airdrop claim|double your|investment profit|casino|betting bonus|"
    r"earn \$|work from home.*\$|telegram premium free|seed phrase)",
    re.I,
)


def _moderation_ignored_sender(sender: dict[str, Any]) -> bool:
    """Service senders are never moderated.

    Messages forwarded from the channel arrive from Telegram's service user
    777000 with ``is_automatic_forward`` set. They are not a bot in the
    ``is_bot`` sense, so the old check deleted the channel's own posts.
    """
    return bool(
        sender.get("is_bot")
        or sender.get("is_automatic_forward")
        or sender.get("id") == 777000
    )


def moderation_command(config: Config, store: StateStore) -> dict[str, Any]:
    config.require("TELEGRAM_BOT_TOKEN")
    telegram = TelegramClient(config.telegram_bot_token)
    last_offset = int(store.data.setdefault("last_runs", {}).get("telegram_update_offset") or 0)
    offset = last_offset + 1 if last_offset else None
    deleted = 0
    seen = 0
    max_update_id = last_offset
    # getUpdates returns at most 100 updates. A busy discussion group can
    # produce more than that between two runs; loop until the queue is empty
    # (bounded) instead of silently dropping the tail.
    for _ in range(20):
        payload: dict[str, Any] = {"timeout": 0, "limit": 100}
        if offset:
            payload["offset"] = offset
        try:
            updates = list(telegram.api("getUpdates", payload) or [])
        except TelegramError as exc:
            if not is_transient_telegram_error(exc):
                raise
            # Owner 18.11: Telegram answered "Bad Gateway" to getUpdates once
            # (00:47Z run 44210707855) and the whole workflow failed with an
            # owner email. Moderation is read-only housekeeping on a cron: a
            # 502/503/timeout must be a quiet skip, and the next scheduled
            # run re-reads the same update queue. A real error (bad token)
            # still raises, alerts and stays visible.
            detail = sanitize(str(exc))[:300]
            logger.warning("Moderation postponed, Telegram temporarily unavailable: %s", detail)
            store.data.setdefault("last_runs", {})["telegram_update_offset"] = max_update_id
            store.event("moderation_skipped", reason=MODERATION_TELEGRAM_SKIP, error=detail)
            store.save()
            return {
                "ok": True, "updates": seen, "deleted": deleted,
                "reason": MODERATION_TELEGRAM_SKIP, "error": detail,
            }
        if not updates:
            break
        seen += len(updates)
        for update in updates:
            update_id = int(update.get("update_id") or 0)
            max_update_id = max(max_update_id, update_id)
            message = update.get("message") or update.get("edited_message") or {}
            if message.get("is_automatic_forward"):
                continue
            chat = message.get("chat") or {}
            if chat.get("type") not in {"group", "supergroup"}:
                continue
            sender = message.get("from") or {}
            if _moderation_ignored_sender(sender):
                continue
            text = str(message.get("text") or message.get("caption") or "")
            urls = re.findall(r"https?://|t\.me/", text, flags=re.I)
            suspicious = bool(_SPAM_RE.search(text)) or len(urls) >= 3
            if not suspicious:
                continue
            try:
                member = telegram.api(
                    "getChatMember",
                    {"chat_id": chat.get("id"), "user_id": sender.get("id")},
                )
                if (member or {}).get("status") in {"creator", "administrator"}:
                    continue
                telegram.delete_message(int(chat["id"]), int(message["message_id"]))
                deleted += 1
            except Exception as exc:  # noqa: BLE001
                logger.info("Moderation delete skipped: %s", sanitize(str(exc))[:160])
        batch_max = max(int(update.get("update_id") or 0) for update in updates)
        max_update_id = max(max_update_id, batch_max)
        offset = batch_max + 1
        if len(updates) < 100:
            break
    store.data.setdefault("last_runs", {})["telegram_update_offset"] = max_update_id
    store.event("moderation_completed", updates=seen, deleted=deleted)
    store.save()
    return {"ok": True, "updates": seen, "deleted": deleted}


def cleanup_test_posts(
    config: Config,
    store: StateStore,
    *,
    confirm: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Delete the Telegram test posts created during the publication test.

    Only the private test channel is touched. The state projection is kept as
    the audit trail; this command removes the messages, not the history.
    """
    config.require("TELEGRAM_BOT_TOKEN")
    if config.telegram_test_channel_id is None:
        return {"ok": False, "reason": "TELEGRAM_TEST_CHANNEL_ID is not set"}
    records = [
        record
        for record in store.published_records()
        if record.get("telegram_message_id")
    ]
    if dry_run or not confirm:
        return {
            "ok": True,
            "dry_run": True,
            "would_delete": len(records),
            "message_ids": [r.get("telegram_message_id") for r in records],
        }
    telegram = TelegramClient(config.telegram_bot_token)
    deleted: list[int] = []
    for record in records:
        message_id = int(record.get("telegram_message_id") or 0)
        try:
            telegram.delete_message(config.telegram_test_channel_id, message_id)
            deleted.append(message_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("cleanup delete failed: %s", sanitize(str(exc))[:200])
    store.event("test_posts_cleaned", deleted=len(deleted), requested=len(records))
    store.save()
    return {"ok": True, "deleted": len(deleted), "message_ids": deleted}


def _news_concluded_without_brief(store: StateStore, today: str) -> bool:
    """True when the day's news slot already ended without publishing a brief.

    ``news_command`` records no marker while a brief may still arrive (a
    transient Gemini skip stays retryable), but the CLI outcome recorder
    writes a ``published: False`` marker for terminal refusals such as a
    duplicate digest. That marker is the "nothing else is coming today"
    fact this command needs.
    """
    marker = (store.data.get("last_runs") or {}).get("news") or {}
    if not str(marker.get("finished_at") or "").startswith(today):
        return False
    if marker.get("published"):
        return False
    return not any(
        str(item.get("published_at") or "").startswith(today)
        for item in (store.data.get("news_topics") or [])
    )


def news_article_command(config: Config, store: StateStore) -> dict[str, Any]:
    """Owner decision (2026-11-07): a SECOND dev.to article for the day.

    A FULL, Gemini-written long read, generated together with the AI Brief
    and stored in ``news_topics``. This command only publishes the finished
    markdown; it never assembles a stub and never calls or modifies
    ``article_of_day()`` (the project article). Make.com, the Sheet, the UTC
    day boundary, the 3-post limit and the timezone are untouched.
    """
    today = datetime.now(timezone.utc).date().isoformat()
    last_runs = store.data.setdefault("last_runs", {})
    marker = last_runs.get("news-article") or {}
    if str(marker.get("finished_at") or "").startswith(today):
        # A retired slot stays retired only while the day truly ended
        # without a brief. If the owner force-published a late brief after
        # all, the companion article still deserves its chance. Legacy
        # markers without an explicit ``published: False`` stay done.
        if marker.get("published") is not False or _news_concluded_without_brief(store, today):
            return {"ok": True, "published": False, "reason": "news_article_already_done"}
    if not config.feature_devto:
        return {"ok": True, "published": False, "reason": "feature_devto_disabled"}
    topics = store.data.get("news_topics") or []
    brief_today = bool(topics) and str(topics[-1].get("published_at") or "").startswith(today)
    if not brief_today:
        # Owner 21.11: on 20.11 the brief was terminally skipped (duplicate
        # digest) and this command kept answering "no brief" without a
        # marker, so the watchdog re-dispatched it until its cap. A merely
        # late brief (19.11, recovered 20:01Z) must stay retryable; a day
        # that ended without a brief retires the slot on a fact.
        if _news_concluded_without_brief(store, today):
            last_runs["news-article"] = {
                "finished_at": iso_now(),
                "reason": "brief_not_from_today",
                "published": False,
            }
            news_marker = (store.data.get("last_runs") or {}).get("news") or {}
            store.event("news_article_retired", reason="brief_not_from_today",
                        news_reason=str(news_marker.get("reason") or ""))
            store.save()
            return {"ok": True, "published": False,
                    "reason": "brief_not_from_today", "retired": True}
        return {"ok": True, "published": False,
                "reason": "no_brief_today" if not topics else "brief_not_from_today"}
    topic = topics[-1]
    config.require("DEV_API_KEY")

    markdown = str(topic.get("article_markdown") or "").strip()
    title = str(topic.get("article_title") or "").strip()
    if not markdown:
        # Generation happens with the brief. If Gemini was unavailable then,
        # rebuild ONCE from the stored structured brief - never a blind series.
        try:
            config.require("GEMINI_API_KEY")
            client = GeminiClient(config.Gemini_api_key, config.Gemini_model,
                                  daily_cap=GeminiDailyCap(store))
            rebuilt = synthesize_news_article(topic.get("brief") or {}, client)
            markdown = rebuilt["article_markdown"]
            title = title or rebuilt["article_title"]
            topic["article_markdown"] = markdown
            topic["article_title"] = title
            store.event("news_article_regenerated", words=len(markdown.split()))
            store.save()
        except Exception as exc:  # noqa: BLE001
            skip = _transient_gemini_skip(store, exc, event="news_article_skipped",
                                          reason=ARTICLE_GEMINI_SKIP, slot="news-article")
            if skip is not None:
                return skip
            reason = sanitize(str(exc))[:300]
            store.event("news_article_skipped", reason="generation_failed", error=reason)
            store.save()
            return {
                "ok": False,
                "published": False,
                "reason": "generation_failed",
                "error": reason,
            }
    if not markdown:
        return {"ok": True, "published": False, "reason": "article_not_ready"}
    # Owner 06.12 (option B): the model identifier is the query. The brief's own
    # ``models`` list supplies it, so the title says Qwen4-35B-A3B instead of
    # "Navigating Apple Neural Engine Bypasses".
    title = news_article_title(
        (title or str(topic.get("headline") or "AI model watch"))[:120],
        topic.get("brief") or {},
    )

    # dev.to re-encodes main_image into 1000x420 fit=cover. The 1200x630
    # Telegram card loses its masthead and footer there, so host a dedicated
    # cover first (owner 08.11: "карточка обрезана").
    cover_url = (_ensure_news_cover(config, topic)
                 or _ensure_devto_cover(config, topic)
                 or str(topic.get("image_url") or ""))
    # Owner 11.11: guarantee the agreed H2/H3 structure even for markdown
    # generated before the normalisation fix. Structural only, no new prose.
    from .content_adapters import ensure_h3_subheadings  # noqa: PLC0415
    markdown = ensure_h3_subheadings(markdown)
    # Owner 06.12: 27 brief articles on dev.to carried zero links - not to a
    # repository, not to the channel. Give the reader a next step and our own
    # write-ups the internal link.
    markdown = with_news_links(markdown, (store.data.get("published") or {}).values())
    # 08.12, live article: "dynamically swapping … dynamically". Same adverb
    # twice in one sentence, and the meta description opened with "TL;DR".
    markdown = fix_indefinite_article(fix_repeated_adverb(markdown))
    devto = DevToClient(config.dev_api_key)
    try:
        result = devto.publish_markdown(
            title,
            markdown,
            tags=("ai", "opensource", "machinelearning", "news"),
            cover_url=cover_url,
            description=news_article_description(markdown),
        )
    except Exception as exc:  # noqa: BLE001
        reason = sanitize(str(exc))[:300]
        store.event("news_article_skipped", reason="publish_failed", error=reason)
        store.save()
        if is_transient_error(exc):
            logger.warning("dev.to temporarily unavailable; article postponed: %s", reason)
            return {"ok": True, "published": False,
                    "reason": ARTICLE_GEMINI_SKIP, "error": reason}
        return {"ok": False, "published": False, "reason": "publish_failed", "error": reason}

    url = str(result.get("url") or "")
    words = len(markdown.split())
    last_runs["news-article"] = {
        "finished_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "devto_id": result.get("id"),
        "url": url,
        "topic_key": topic.get("topic_key"),
        "published": True,
        "words": words,
        "title": title,
    }
    store.event("news_article_published", devto_id=result.get("id"), url=url, words=words)
    store.save()
    return {
        "ok": True,
        "published": True,
        "devto_id": result.get("id"),
        "url": url,
        "words": words,
        "title": title,
    }


def quality_fix_command(config: Config, store: StateStore) -> dict[str, Any]:
    """Owner 08.11: fix the LIVE AI Brief post and companion article in place.

    No duplicate Telegram message and no second dev.to article. Re-renders
    the card with a meaningful headline, removes duplicated rumours and the
    duplicated closing question, regenerates the long read with a comments
    CTA, and hosts a dedicated 1000x420 dev.to cover.
    """
    topics = store.data.get("news_topics") or []
    last_runs = store.data.setdefault("last_runs", {})
    marker = last_runs.get("news-article") or {}
    if not topics:
        return {"ok": True, "reason": "no_brief"}
    day = str(marker.get("finished_at") or "")[:10]
    topic = next(
        (
            item for item in reversed(topics)
            if day and str(item.get("published_at") or "").startswith(day)
        ),
        None,
    ) or topics[-1]
    brief = dict(topic.get("brief") or {})
    if not brief:
        return {"ok": True, "reason": "brief_not_stored"}
    # The stored hook is the old telemetry string; the new formatter rebuilds
    # a meaningful line from the audited stories instead.
    brief["narrative_hook"] = str(brief.get("narrative_hook") or brief.get("hook") or "")
    brief["card_hook_raw"] = str(brief.get("card_hook") or "")
    brief["unconfirmed_claims"] = dedupe_claims(brief.get("unconfirmed_claims"))
    config.require("TELEGRAM_BOT_TOKEN", "GEMINI_API_KEY", "DEV_API_KEY")

    names = brief_covered_names(brief)
    stories = brief_stories(brief)
    preview_url = str(topic.get("image_url") or "")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            benefit = card_benefit_line(brief)
            card = render_ai_brief_card_v5(
                str(brief.get("headline") or "AI model watch"),
                benefit,
                " · ".join([card_identifier(brief, benefit)] or names[:1]),
                Path(tmp) / "ai-brief.png",
                stories=len(stories),
                subhead=brief_card_inside(brief),
                facts_line="  ·  ".join(brief_number_facts(brief)[:3]),
                date_label=str(topic.get("published_at") or "")[:10],
            )
            uploaded, _host = _host_local_image(
                config, card.read_bytes(), filename="ai-brief-quality-fix.png"
            )
            if uploaded:
                preview_url = uploaded
    except Exception as exc:  # noqa: BLE001 - keep the old image, edit the text
        logger.warning("quality fix card failed: %s", type(exc).__name__)

    text = format_ai_brief_digest(brief)
    message_id = int(topic.get("telegram_message_id") or 0)
    edited = False
    if message_id:
        try:
            TelegramClient(config.telegram_bot_token).edit_text(
                config.telegram_chat_id, message_id, text, preview_url=preview_url
            )
            edited = True
        except Exception as exc:  # noqa: BLE001
            logger.warning("quality fix telegram edit failed: %s", type(exc).__name__)

    topic["image_url"] = preview_url
    topic["brief"] = brief
    topic["devto_cover_url"] = ""  # force a fresh 1000x420 cover
    topic["news_cover_url"] = ""  # and a fresh brief cover (owner 06.12)

    client = GeminiClient(config.Gemini_api_key, config.Gemini_model,
                          daily_cap=GeminiDailyCap(store))
    article = synthesize_news_article(brief, client)
    title = article["article_title"]
    markdown = article["article_markdown"]
    topic["article_title"] = title
    topic["article_markdown"] = markdown
    cover_url = (_ensure_news_cover(config, topic)
                 or _ensure_devto_cover(config, topic) or preview_url)
    article_id = marker.get("devto_id")
    devto = DevToClient(config.dev_api_key)
    if article_id:
        result = devto.update_markdown(
            article_id, title, markdown,
            tags=("ai", "opensource", "machinelearning", "news"),
            cover_url=cover_url,
        )
        action = "updated"
        marker["words"] = len(markdown.split())
        marker["title"] = title
        marker["updated_at"] = iso_now()
    else:
        result = devto.publish_markdown(
            title, markdown,
            tags=("ai", "opensource", "machinelearning", "news"),
            cover_url=cover_url,
        )
        action = "created"
        marker = {
            "devto_id": result.get("id"), "url": result.get("url"),
            "published": True, "words": len(markdown.split()), "title": title,
            "finished_at": iso_now(),
        }
        last_runs["news-article"] = marker
    store.event(
        "quality_fix_applied", action=action, telegram_edited=edited,
        words=len(markdown.split()), devto_id=marker.get("devto_id"),
    )
    store.save()
    return {
        "ok": True, "action": action, "telegram_edited": edited,
        "devto_id": marker.get("devto_id"), "words": len(markdown.split()),
        "title": title, "cover_url": cover_url,
    }


# The eye replaced the empty checkbox on 07.12: the header used the same glyph
# as the rumour lines under it, so it read as one more rumour. Old posts still
# carry the checkbox, and the repair path must keep finding them.
_RUMOUR_HEADER = "<b>👀 Rumours we're keeping an eye on</b>"
_RUMOUR_HEADERS = (_RUMOUR_HEADER, "<b>◻️ Rumours we're keeping an eye on</b>")


def replace_rumour_block(text_html: str, claims: list[str]) -> str | None:
    """Swap only the rumour lines of an already published brief.

    Everything else — hook, stories, question, card link — stays byte-identical.
    """
    header = next((h for h in _RUMOUR_HEADERS if h in text_html), "")
    if not header:
        return None
    head, tail = text_html.split(header, 1)
    match = re.match(r"\n\n(?:◻️ <i>.*?</i>\n?)+", tail, re.S)
    if not match:
        return None
    if not claims:
        return head + tail[match.end():].lstrip("\n")
    lines = "".join(f"◻️ <i>{html.escape(claim, quote=False)}</i>\n" for claim in claims)
    return head + _RUMOUR_HEADER + "\n\n" + lines + tail[match.end():]


def replace_brief_hook(text_html: str, hook: str) -> str:
    """Repair a hook that was clipped mid-word in an already published brief."""
    if not hook:
        return text_html
    return re.sub(
        r"(<b>)([^<]*)(</b>\n\n🧬)",
        lambda m: m.group(1) + html.escape(hook, quote=False) + m.group(3),
        text_html,
        count=1,
    )


def _live_brief_hook(channel: str, message_id: int) -> str:
    """Recover the published hook from the public post page.

    Used only for older briefs that predate ``post_text`` in state. Read-only,
    best-effort: if the page is unavailable the caller edits nothing.
    """
    url = f"https://t.me/s/{channel}/{message_id}?embed=1&mode=tme"
    try:
        response = requests.get(
            url, timeout=20,
            headers={"User-Agent": "Mozilla/5.0 (compatible; ghos-v6)"},
        )
        if response.status_code != 200:
            return ""
        page = response.text
    except Exception as exc:  # noqa: BLE001 - best effort only
        logger.warning("brief hook fetch failed: %s", type(exc).__name__)
        return ""
    marker = f'data-post="{channel}/{message_id}"'
    start = page.find(marker)
    if start < 0:
        return ""
    segment = page[start:]
    nxt = segment.find('data-post="', len(marker))
    if nxt > 0:
        segment = segment[:nxt]
    body = re.search(
        r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>',
        segment, re.S,
    )
    if not body:
        return ""
    clean = re.sub(r'<i class="emoji".*?</i>', "", body.group(1), flags=re.S)
    hook = re.search(r"<br\s*/?><br\s*/?><b>(.*?)</b>", clean, re.S)
    if not hook:
        return ""
    return html.unescape(re.sub(r"<[^>]+>", "", hook.group(1))).strip()


def brief_dedup_fix_command(config: Config, store: StateStore) -> dict[str, Any]:
    """Owner 08.11 / 09.11: repair the LIVE brief's rumour block and hook.

    In-place ``editMessageText`` only. No new Telegram post, no new card, no
    Gemini call, no dev.to article, no change to any other live message.
    Returns ``ok: false`` and touches nothing when the exact text cannot be
    reconstructed. Idempotent: a second run returns ``already_clean``.
    """
    topics = store.data.get("news_topics") or []
    if not topics:
        return {"ok": True, "reason": "no_brief"}
    topic = topics[-1]
    message_id = int(topic.get("telegram_message_id") or 0)
    if not message_id:
        return {"ok": False, "reason": "no_message_id"}
    brief = dict(topic.get("brief") or {})
    if not brief:
        return {"ok": True, "reason": "brief_not_stored"}
    before = [str(item) for item in (brief.get("unconfirmed_claims") or [])]
    # Owner 09.11: dedupe AND keep only technology rumours. Never fill three
    # slots with personal/corporate gossip from the channels.
    claims = [c for c in dedupe_claims(before) if is_rumour_relevant(c)]

    post_text = str(topic.get("post_text") or "")
    text = replace_rumour_block(post_text, claims) if post_text else None
    if text is None:
        hook = str(topic.get("narrative_hook") or "") or _live_brief_hook(
            str(config.telegram_chat_id).lstrip("@"), message_id
        )
        if not hook:
            return {"ok": False, "reason": "live_text_unavailable",
                    "message_id": message_id}
        brief["narrative_hook"] = hook
        brief["unconfirmed_claims"] = claims
        text = format_ai_brief_digest(brief)
    if not text:
        return {"ok": False, "reason": "render_failed", "message_id": message_id}

    full_hook = str(topic.get("narrative_hook") or "")
    hook_repaired = False
    if post_text and full_hook:
        repaired = replace_brief_hook(
            text, _clip_preserving(full_hook, 320, brief_model_names(brief))
        )
        hook_repaired = repaired != text
        text = repaired
    # 08.12: the same repair also drops model names the brief does not cover,
    # so the "In this brief" line cannot keep a model the card no longer names.
    synced = replace_models_line(text, " · ".join(brief_covered_names(brief)[:12]))
    models_repaired = synced != text
    # 08.12: the owner asked what "no ads, no hype" is doing in the post.
    text = replace_masthead(fix_subject_verb_agreement(synced))
    if post_text and text == post_text:
        return {"ok": True, "reason": "already_clean", "message_id": message_id,
                "claims": claims}

    config.require("TELEGRAM_BOT_TOKEN")
    try:
        TelegramClient(config.telegram_bot_token).edit_text(
            config.telegram_chat_id, message_id, text,
            preview_url=str(topic.get("image_url") or ""),
        )
    except Exception as exc:  # noqa: BLE001 - report honestly, never repost
        return {"ok": False, "reason": "edit_failed",
                "error": type(exc).__name__, "message_id": message_id}

    brief["unconfirmed_claims"] = claims
    topic["brief"] = brief
    topic["post_text"] = text
    prune_rumour_memory(store, claims)
    store.event("brief_rumours_repaired", message_id=message_id,
                before=len(before), after=len(claims),
                hook_repaired=hook_repaired, models_repaired=models_repaired)
    store.save()
    return {"ok": True, "edited": True, "message_id": message_id,
            "before": len(before), "after": len(claims),
            "hook_repaired": hook_repaired,
            "models_repaired": models_repaired, "claims": claims}
