"""Platform-native content adapters.

Gemini produces one canonical, fact-checked content object.  This
module turns that object into native copy for each surface instead of
copy/pasting the same paragraph everywhere:

* Bluesky: one sharp idea + repo link, hard 300-character budget.
* Facebook: plain-language Page post with context and a question.
* dev.to: searchable article wrapper with TL;DR and discussion CTA.

The voice is intentionally stable across surfaces: a curious senior
developer-editor.  No fake first-person testing, no inherited hype,
benefit first, proof points second, details progressively disclosed.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from .formatter import _canonical_tag, _language_icon as _shared_language_icon

BLUESKY_LIMIT = 300
FACEBOOK_TARGET = 1800

_LANG_TAG = {
    "c++": "cpp",
    "c#": "csharp",
    "f#": "fsharp",
    "objective-c": "objc",
    "jupyter notebook": "jupyter",
}

_DEVTO_TAG_ALIASES = {
    "agent-skills": "ai",
    "developer-tools": "tools",
    "developer_tools": "tools",
    "developer-tool": "tools",
    "developertools": "tools",
    "devtools": "tools",
    "security-and-analysis": "security",
    "security and analysis": "security",
    "machine-learning": "machinelearning",
    "open-source": "opensource",
    # Categories our own ranker uses, mapped to the dev.to tag for that field.
    "games": "gamedev",
    "game": "gamedev",
    "web": "webdev",
    "cli": "tools",
    "productivity tools": "productivity",
    "ai agents": "agents",
}

#: dev.to's own tag list, in the order its API returns it: GET /api/tags,
#: measured 06.12.2026 (100 tags). dev.to is a search surface, and a tag that
#: is not in this vocabulary is a dead end - it creates a tag page nobody
#: browses. Order is the platform's own ranking, so the first tags it returns
#: are the ones readers actually follow.
_DEVTO_TAG_ORDER = (
    "ai", "webdev", "programming", "javascript", "productivity", "beginners",
    "tutorial", "python", "devops", "opensource", "security", "react", "career",
    "discuss", "automation", "machinelearning", "architecture", "news", "api",
    "archlinux", "blockchain", "node", "aws", "java", "typescript", "web3",
    "crypto", "cloud", "css", "database", "llm", "testing", "android", "learning",
    "showdev", "agents", "rust", "startup", "cybersecurity", "linux", "kubernetes",
    "performance", "php", "seo", "nextjs", "github", "go", "datascience",
    "reviews", "mobile", "frontend", "html", "softwaredevelopment", "tools",
    "marketing", "docker", "saas", "dotnet", "codenewbie", "development",
    "backend", "design", "devchallenge", "bitcoin", "software", "gamedev",
    "angular", "coding", "softwareengineering", "azure", "data", "mcp", "git",
    "postgres", "csharp", "watercooler", "cryptocurrency", "education", "privacy",
    "vue", "sql", "computerscience", "laravel", "algorithms", "ruby", "flutter",
    "ios", "reactnative", "community", "codepen", "science", "chatgpt",
    "wordpress", "vscode", "tooling", "writing", "serverless", "analytics",
    "claude", "networking",
)
_DEVTO_TAG_RANK = {name: index for index, name in enumerate(_DEVTO_TAG_ORDER)}

#: GitHub language → the dev.to tag a reader actually follows. A language with
#: no dev.to tag (C++, Swift, Kotlin, Shell) contributes no tag instead of a
#: dead one.
_DEVTO_LANGUAGE_TAGS = {
    "javascript": "javascript", "typescript": "typescript", "python": "python",
    "java": "java", "go": "go", "rust": "rust", "php": "php", "ruby": "ruby",
    "c#": "csharp", ".net": "dotnet", "html": "html", "css": "css", "vue": "vue",
    "dart": "flutter", "swift": "ios", "kotlin": "android",
}

#: Words a project uses about itself → the dev.to tag for that field. Only
#: words the post itself contains count; nothing is assumed.
_DEVTO_KEYWORD_TAGS = {
    "ai": "ai", "llm": "llm", "agent": "agents", "agents": "agents",
    "mcp": "mcp", "docker": "docker", "kubernetes": "kubernetes", "linux": "linux",
    "self-hosted": "opensource", "selfhosted": "opensource", "cli": "tools",
    "api": "api", "database": "database", "sql": "sql", "security": "security",
    "privacy": "privacy", "automation": "automation", "productivity": "productivity",
    "game": "gamedev", "gamedev": "gamedev", "vscode": "vscode", "git": "git",
    "nextjs": "nextjs", "react": "react", "vue": "vue", "svelte": "javascript",
    "postgres": "postgres", "wordpress": "wordpress", "chatgpt": "chatgpt",
    "claude": "claude", "tutorial": "tutorial", "beginners": "beginners",
    "command line": "tools", "emulator": "gamedev", "raises": "machinelearning",
}

_GENERIC_TOPICS = {"github", "awesome", "awesome-list", "open-source", "opensource"}
_BLOCKED_TAG_TERMS = ("antidetect", "undetected", "stealth", "bypass")


def _blocked_tag_value(value: Any) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", "", str(value or "").lower())
    return any(term in normalized for term in _BLOCKED_TAG_TERMS)


def clean_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def clip_text(value: Any, limit: int) -> str:
    text = clean_text(value)
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit <= 1:
        return "…"[:limit]
    cut = text[: limit - 1].rstrip()
    if ". " in cut:
        sentence = cut.rsplit(". ", 1)[0]
        if len(sentence) >= max(35, int(limit * 0.55)):
            return sentence.rstrip(".") + "."
    word = cut.rsplit(" ", 1)[0]
    return (word or cut).rstrip(" ,;:") + "…"


def _sentences(value: Any, limit: int) -> str:
    text = clean_text(value)
    if len(text) <= limit:
        return text
    parts = re.split(r"(?<=[.!?])\s+", text)
    out = ""
    for part in parts:
        candidate = f"{out} {part}".strip()
        if len(candidate) > limit:
            break
        out = candidate
    return out or clip_text(text, limit)


def _fmt_num(value: Any) -> str:
    try:
        return f"{int(value):,}".replace(",", " ")
    except (TypeError, ValueError):
        return "0"


def license_name(record: dict[str, Any]) -> str:
    lic = record.get("license")
    if isinstance(lic, dict):
        return clean_text(lic.get("spdx_id") or lic.get("name") or "")
    return clean_text(lic)


def record_name(record: dict[str, Any]) -> str:
    return clean_text(record.get("name") or record.get("full_name") or "Open-source project")


def repo_url(record: dict[str, Any]) -> str:
    url = clean_text(record.get("url") or record.get("html_url") or "")
    if url.startswith("https://"):
        return url
    full_name = clean_text(record.get("full_name") or "")
    return f"https://github.com/{full_name}" if "/" in full_name else ""


def public_telegram_link(record: dict[str, Any]) -> str:
    link = clean_text(record.get("telegram_link") or "")
    if not link.startswith("https://t.me/"):
        return ""
    if "/c/" in link or "/+" in link or "joinchat" in link:
        return ""
    return link


def breakdown_url(record: dict[str, Any]) -> str:
    telegraph = clean_text(record.get("telegraph_url") or "")
    if telegraph.startswith("https://"):
        return telegraph
    return public_telegram_link(record)


TELEGRAM_CHANNEL_URL = "https://t.me/GitHub_Open_Source"


def language_icon(record: dict[str, Any]) -> str:
    return _shared_language_icon(record)


def telegram_cta_url(record: dict[str, Any]) -> str:
    """Best public Telegram destination: this post, else the channel."""
    return public_telegram_link(record) or TELEGRAM_CHANNEL_URL


def telegram_cta_line(record: dict[str, Any], *, compact: bool = False) -> str:
    """Return-loop CTA for external surfaces.

    External posts must grow the Telegram channel, not only send
    readers to a third-party repository. Private ``t.me/c`` test links
    are filtered by :func:`public_telegram_link`, so test crossposts
    fall back to the public channel URL.
    """
    specific = public_telegram_link(record)
    if specific:
        return f"Discuss: {specific}" if compact else f"💬 Discuss on Telegram: {specific}"
    return (
        f"Daily picks: {TELEGRAM_CHANNEL_URL}"
        if compact
        else f"📣 Daily open-source picks on Telegram: {TELEGRAM_CHANNEL_URL}"
    )


def facebook_media_url(record: dict[str, Any]) -> str:
    """Public image URL for the Page post, or ``""``.

    ``opengraph.githubassets.com`` is reachable only from GitHub's own
    pages for the repo owner context — Meta often fails to fetch it, and the
    result is a Page post with no picture. Better to hand make.com an empty
    string and let the scenario fall back than to ship a dead URL.
    """
    url = str(record.get("image_url") or "")
    if not url.startswith("https://"):
        return ""
    if "opengraph.githubassets.com" in url:
        return ""
    return url


def Facebook_link_url(record: dict[str, Any]) -> str:
    return breakdown_url(record) or repo_url(record)


def surface_field(generated: dict[str, Any] | None, key: str) -> str:
    """Read a per-platform rewrite produced by GeminiClient.generate_surfaces.

    Falls back to an empty string so every caller keeps its old behaviour
    when the second call is unavailable (no key, quota, older record).
    """
    surfaces = (generated or {}).get("surfaces") or {}
    if not isinstance(surfaces, dict):
        return ""
    return clean_text(surfaces.get(key) or "")


def surface_markdown(generated: dict[str, Any] | None, key: str) -> str:
    """Read a Markdown body without flattening its paragraphs or headings.

    ``surface_field`` deliberately collapses whitespace for one-line copy.
    Applying it to an article turns every ``##`` heading into inline text,
    which dev.to then renders as one unreadable wall of prose.
    """
    surfaces = (generated or {}).get("surfaces") or {}
    if not isinstance(surfaces, dict):
        return ""
    return str(surfaces.get(key) or "").strip()


def _surface_or(fallback: str, value: str, limit: int) -> str:
    value = clean_text(value)
    if not value:
        return fallback
    return clip_text(value, limit)


def _generated(record: dict[str, Any], generated: dict[str, Any] | None) -> dict[str, Any]:
    if generated is not None:
        return generated
    value = record.get("generated")
    return value if isinstance(value, dict) else {}


def _hook(record: dict[str, Any], generated: dict[str, Any]) -> str:
    return clip_text(
        generated.get("hook") or generated.get("social_text") or record.get("description") or "",
        160,
    )


def _summary(record: dict[str, Any], generated: dict[str, Any]) -> str:
    return clean_text(generated.get("summary") or record.get("description") or "")


def _features(generated: dict[str, Any]) -> list[str]:
    features: list[str] = []
    for item in generated.get("key_features") or []:
        value = clip_text(item, 120)
        if value and value not in features:
            features.append(value)
    return features


def _lead(record: dict[str, Any], generated: dict[str, Any]) -> str:
    name = record_name(record)
    hook = _hook(record, generated).rstrip(".")
    if not hook:
        return name
    if hook.lower().startswith(name.lower()):
        return hook
    return f"{name} — {hook[0].lower() + hook[1:] if len(hook) > 1 else hook.lower()}"


def _detail(record: dict[str, Any], generated: dict[str, Any]) -> str:
    summary = _sentences(_summary(record, generated), 220)
    hook = _hook(record, generated)
    if summary and summary.lower() not in hook.lower() and hook.lower() not in summary.lower():
        return summary
    for key in ("why_now", "verdict", "who_for"):
        value = clip_text(generated.get(key), 190)
        if value:
            return value
    features = _features(generated)
    return features[0] if features else summary


_RAW_TAG_ALIASES = {
    "agent-skills": "ai agents",
    "developer-tools": "devtools",
    "security-and-analysis": "security",
    "security and analysis": "security",
}

_TAG_WORD_SPECIAL = {
    "ai": "AI",
    "api": "API",
    "cli": "CLI",
    "css": "CSS",
    "devtools": "DevTools",
    "html": "HTML",
    "javascript": "JavaScript",
    "llm": "LLM",
    "mcp": "MCP",
    "ml": "ML",
    "opensource": "OpenSource",
    "typescript": "TypeScript",
    "ui": "UI",
    "ux": "UX",
}


def _tag_words(value: Any) -> list[str]:
    raw = clean_text(value).lower()
    raw = _RAW_TAG_ALIASES.get(raw, raw)
    raw = _LANG_TAG.get(raw, raw)
    return [word for word in re.split(r"[^a-z0-9]+", raw) if word]


def _camel_tag(value: Any) -> str:
    words = _tag_words(value)
    if not words:
        return ""
    if words == ["opensource"] or words == ["open", "source"]:
        return "OpenSource"
    return "".join(_TAG_WORD_SPECIAL.get(word, word[:1].upper() + word[1:]) for word in words)

def _valid_tag(tag: str) -> bool:
    """A hashtag has to start with a letter on every platform we post to.

    "#3d_modeling" is plain text on Telegram, Mastodon, Bluesky and dev.to, so
    a topic that only yields a leading digit is dropped instead of published.
    """
    return bool(tag) and tag[0].isalpha()


def _lower_tag(value: Any) -> str:
    raw = clean_text(value).lower()
    raw = _LANG_TAG.get(raw, raw)
    return re.sub(r"[^a-z0-9_]+", "_", raw).strip("_")


def _raw_tag_values(record: dict[str, Any], generated: dict[str, Any]) -> list[str]:
    values: list[str] = []
    for value in (
        record.get("language"),
        generated.get("category") or record.get("category"),
        *(record.get("topics") or []),
    ):
        text = clean_text(value)
        if (
            text
            and not _blocked_tag_value(text)
            and text.lower() not in _GENERIC_TOPICS
            and text not in values
        ):
            values.append(text)
    return values


def hashtags(
    record: dict[str, Any],
    generated: dict[str, Any] | None = None,
    *,
    limit: int = 4,
    camel: bool = True,
) -> str:
    generated = _generated(record, generated)
    formatter = _camel_tag if camel else _lower_tag
    tags: list[str] = []
    seen: set[str] = set()
    for value in ["open source", *_raw_tag_values(record, generated)]:
        # Owner 04.12: the same vocabulary rule as on Telegram - a raw GitHub
        # label ("compatibility-layer", "directx-12") is not a tag anyone
        # searches for, on Bluesky neither.
        canonical = _canonical_tag(value)
        if not canonical:
            continue
        tag = formatter(canonical)
        key = tag.lower()
        if _valid_tag(tag) and key not in seen:
            tags.append(tag)
            seen.add(key)
        if len(tags) >= limit:
            break
    return " ".join(f"#{tag}" for tag in tags[:limit])


def _devto_tag(value: Any) -> str:
    """One dev.to tag people can actually follow, or "" if it does not exist."""
    if _blocked_tag_value(value):
        return ""
    raw = clean_text(value).lower()
    raw = _DEVTO_TAG_ALIASES.get(raw, raw)
    tag = re.sub(r"[^a-z0-9]+", "", _LANG_TAG.get(raw, raw))[:30]
    if not _valid_tag(tag) or tag not in _DEVTO_TAG_RANK:
        return ""
    return tag


def devto_tags(record: dict[str, Any], generated: dict[str, Any] | None = None) -> list[str]:
    """Up to four dev.to tags, chosen from dev.to's own measured vocabulary.

    Owner 06.12: dev.to is the only surface that compounds (Google indexes it),
    yet the tag line was built from GitHub topics - words dev.to does not
    serve, so every article sat on a tag page nobody browses. Tags now come
    from the platform's own list, ordered by its ranking, and a language with
    no dev.to tag (C++, Swift) contributes none instead of a dead one.
    """
    generated = _generated(record, generated)
    tags: list[str] = []

    def add(value: Any) -> None:
        tag = _devto_tag(value)
        if tag and tag not in tags:
            tags.append(tag)

    add("opensource")
    # The language is the most specific search word a reader types, so it is
    # never displaced by a broader topic.
    add(_DEVTO_LANGUAGE_TAGS.get(clean_text(record.get("language")).lower(), ""))
    ranked: list[tuple[int, str]] = []
    haystack = " ".join([
        clean_text(record.get("description")),
        " ".join(str(t) for t in (record.get("topics") or [])),
    ]).lower()
    for value in [generated.get("category") or record.get("category"), *(record.get("topics") or [])]:
        tag = _devto_tag(value)
        if tag and tag not in tags:
            ranked.append((_DEVTO_TAG_RANK.get(tag, 10_000), tag))
    for word, tag in _DEVTO_KEYWORD_TAGS.items():
        if re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", haystack) and tag not in tags:
            ranked.append((_DEVTO_TAG_RANK.get(tag, 10_000), tag))
    for _rank, tag in sorted(ranked):
        if tag not in tags and len(tags) < 4:
            tags.append(tag)
    return tags[:4]


def image_alt_text(record: dict[str, Any], generated: dict[str, Any] | None = None) -> str:
    generated = _generated(record, generated)
    name = clean_text(record.get("full_name") or record_name(record))
    hook = clip_text(_hook(record, generated) or _summary(record, generated), 180)
    facts = [
        clean_text(record.get("language") or ""),
        license_name(record),
        f"⭐ {_fmt_num(record.get('stars'))}" if record.get("stars") is not None else "",
    ]
    fact_text = ", ".join(part for part in facts if part)
    kind = clean_text(record.get("visual_kind") or "")
    if kind == "readme":
        prefix = f"Demo or screenshot from the README of {name}."
    elif kind == "card":
        prefix = f"Branded cover card for {name}."
    elif kind == "opengraph":
        prefix = f"GitHub preview image for {name}."
    else:
        prefix = f"Cover image for {name}."
    return clip_text(" ".join(part for part in [prefix, hook, fact_text] if part), 420)


def _fit_parts(parts: list[str], limit: int) -> str:
    text = "\n\n".join(part for part in parts if part).strip()
    if len(text) <= limit:
        return text
    # Preserve the final link/tag block.  Shorten everything before it.
    if len(parts) < 2:
        return clip_text(text, limit)
    suffix = parts[-1]
    body = "\n\n".join(parts[:-1])
    budget = max(0, limit - len(suffix) - 2)
    return (clip_text(body, budget) + "\n\n" + suffix).strip()[:limit].rstrip()


def build_bluesky_text(record: dict[str, Any], generated: dict[str, Any] | None = None) -> str:
    """One complete Bluesky post: hook + detail + repo + Telegram loop.

    The Telegram return CTA outranks hashtags; both are included only
    when the 300-character budget leaves room for a useful body.
    """
    generated = _generated(record, generated)
    url = repo_url(record) or breakdown_url(record)
    tg_line = telegram_cta_line(record, compact=True)
    tags = hashtags(record, generated, limit=1, camel=True)
    suffix_candidates: list[str] = []
    if url and tg_line and tags:
        suffix_candidates.append(f"{url}\n{tg_line} {tags}")
    if url and tg_line:
        suffix_candidates.append(f"{url}\n{tg_line}")
    if url:
        suffix_candidates.append(url)
    elif tg_line:
        suffix_candidates.append(tg_line)
    suffix = next(
        (candidate for candidate in suffix_candidates if BLUESKY_LIMIT - len(candidate) - 2 >= 95),
        suffix_candidates[-1] if suffix_candidates else "",
    )

    # Headline written for this surface when we have one; the shared hook
    # is a Telegram sentence and reads like a manual in a feed.
    lead = surface_field(generated, "bluesky_headline")
    if not lead:
        lead = _lead(record, generated)
    icon = language_icon(record)
    if lead and icon and not surface_field(generated, "bluesky_headline"):
        lead = f"{icon} {lead}"
    body_budget = max(60, BLUESKY_LIMIT - len(suffix) - 2)
    lead = clip_text(lead, max(70, min(132, body_budget - 55)))
    remaining = body_budget - len(lead) - 2
    parts = [lead]
    if remaining >= 45:
        # Prefer a complete concrete detail over an ellipsized summary.
        candidates = [
            surface_field(generated, "bluesky_lead"),
            *(_features(generated)[:2]),
            clip_text(generated.get("verdict"), 180),
            clip_text(generated.get("social_text"), 180),
            clip_text(generated.get("why_now"), 190),
            _detail(record, generated),
        ]
        detail = ""
        for candidate in candidates:
            candidate = clean_text(candidate)
            if candidate and candidate.lower() not in lead.lower() and len(candidate) <= remaining:
                detail = candidate
                break
        if not detail:
            detail = clip_text(_detail(record, generated), remaining)
        if detail:
            parts.append(detail)
    if suffix:
        parts.append(suffix)
    return _fit_parts(parts, BLUESKY_LIMIT)


def build_Facebook_text(record: dict[str, Any], generated: dict[str, Any] | None = None) -> str:
    """Structured plain-text Facebook post with a Telegram return loop."""
    generated = _generated(record, generated)
    name = record_name(record)
    fb_headline = surface_field(generated, "Facebook_headline")
    fb_lead = surface_field(generated, "Facebook_lead")
    hook = fb_headline or _hook(record, generated)
    icon = language_icon(record)
    title = (
        f"{icon} {name} — {hook}"
        if hook and not hook.lower().startswith(name.lower())
        else f"{icon} {hook or name}"
    ).strip()
    proof_bits = [
        f"⭐ {_fmt_num(record.get('stars'))} stars" if record.get("stars") is not None else "",
        f"🍴 {_fmt_num(record.get('forks'))} forks" if record.get("forks") is not None else "",
        f"{icon} {clean_text(record.get('language') or '')}" if clean_text(record.get("language") or "") else "",
        f"📜 {license_name(record)}" if license_name(record) else "",
    ]
    proof = " · ".join(bit for bit in proof_bits if bit)
    # A body written for this surface beats reassembling shared fields:
    # Facebook readers are the least technical audience we have, and a
    # "WHAT IT DOES / WHAT STANDS OUT" wall of feature bullets is the exact
    # shape they scroll past.
    fb_body = surface_field(generated, "Facebook_body")
    summary = _sentences(fb_body or fb_lead or _summary(record, generated), 900)
    why = clip_text(generated.get("why_now") or generated.get("verdict"), 280)
    who = clip_text(generated.get("who_for"), 240)
    quick = str(generated.get("quick_start") or record.get("quick_start") or "").strip()
    quick_lines = "\n".join(line.rstrip() for line in quick.splitlines()[:5])[:360]
    question = clip_text(
        generated.get("discussion_question") or "Would you try this in a real project? Why?",
        180,
    )
    features = _features(generated)[:4]
    parts = [title]
    if proof:
        parts.append(proof)
    parts.append("━━━━━━━━━━━━")
    if record.get("is_dual_use") or generated.get("safety") == "dual_use":
        parts.append("⚠️ Dual-use security tool — shared for security research and education.")
    if summary:
        parts.append(f"🧭 WHAT IT DOES\n{summary}")
    if features and not fb_body:
        parts.append("✨ WHAT STANDS OUT\n" + "\n".join(f"• {feature}" for feature in features))
    if why:
        parts.append(f"📌 WHY IT MATTERS\n{why}")
    if who:
        parts.append(f"🎯 GOOD FIT FOR\n{who}")
    if quick_lines:
        parts.append("⚡ QUICK START\n" + quick_lines)

    final_lines = ["━━━━━━━━━━━━"]
    if question:
        final_lines.append(f"💬 {question}")
    final_lines.append(telegram_cta_line(record))
    url = repo_url(record)
    if url:
        final_lines.append(f"GitHub: {url}")
    breakdown = breakdown_url(record)
    if breakdown and breakdown != url:
        final_lines.append(f"Full breakdown: {breakdown}")
    tags = hashtags(record, generated, limit=3, camel=True)
    if tags:
        final_lines.append(tags)
    parts.append("\n".join(final_lines))

    text = "\n\n".join(part for part in parts if part).strip()
    if len(text) <= FACEBOOK_TARGET:
        return text
    # The final block (question + Telegram loop + links) is one part,
    # so fitting preserves the funnel instead of clipping it away.
    return _fit_parts(parts, FACEBOOK_TARGET)

def build_crosspost_text(
    platform: str,
    record: dict[str, Any],
    generated: dict[str, Any] | None = None,
) -> str:
    # Normalise hard: the caller passes "Facebook", the state file may hold
    # "facebook".  Comparing a lowercased key against a capitalised literal
    # is exactly how the Facebook branch used to be skipped, silently
    # degrading a 1 558-char post into a 169-char fallback.
    key = clean_text(platform).lower()
    if key == "bluesky":
        return build_bluesky_text(record, generated)
    if key in {"mastodon", "hachyderm"}:
        return build_mastodon_text(record, generated)
    if key == "facebook":
        return build_Facebook_text(record, generated)
    # Any future platform still has to carry the return loop: a crosspost
    # that does not point back to the channel is a donation, not growth.
    lead = clip_text(_lead(record, _generated(record, generated)), 380)
    return f"{lead}\n\n{telegram_cta_line(record)}"


#: Mastodon instances keep the 500-character default; hachyderm.io does too.
#: The composer budgets below it so the bot label always fits at the end.
MASTODON_LIMIT = 500


def build_mastodon_text(record: dict[str, Any], generated: dict[str, Any] | None = None) -> str:
    """One status for Mastodon: what it is, what it needs, where it lives.

    Different network, different habits. A Mastodon reader expects a link and
    a reason to click it; the reply-culture means a question works here where
    it would die on Bluesky. Hashtags are CamelCase because screen readers
    and the instance's own search both split them that way.
    """
    generated = _generated(record, generated)
    url = repo_url(record) or breakdown_url(record)
    tg_line = telegram_cta_line(record, compact=True)
    # "#C" is not a tag anyone follows; single letters are dropped.
    tags = " ".join(tag for tag in hashtags(record, generated, limit=2, camel=True).split()
                    if len(tag) > 3)
    tail_parts = [p for p in (url, tg_line) if p]
    tail = "\n".join(tail_parts)
    suffix = f"{tail}\n{tags}" if tags else tail
    room = MASTODON_LIMIT - len(suffix) - 24  # 24: bot label + breathing space
    lead = surface_field(generated, "mastodon_headline") or _lead(record, generated)
    lead = clip_text(lead, max(90, min(150, room - 60)))
    parts = [lead]
    remaining = room - len(lead) - 2
    if remaining >= 45:
        # A concrete requirement is the most useful second line we own.
        requirement = next(
            (clean_text(item) for item in requirements_bullets(generated) if clean_text(item)),
            "",
        )
        detail = requirement or next((clean_text(f) for f in _features(generated) if clean_text(f)), "")
        if detail:
            detail = clip_text(detail, max(40, min(remaining, 120)))
            if requirement:
                detail = f"What it needs: {detail}"
            parts.append(detail)
    body = "\n\n".join(part for part in parts if part)
    return f"{body}\n\n{suffix}" if suffix else body


def build_devto_title(record: dict[str, Any], generated: dict[str, Any] | None = None) -> str:
    """The H1 dev.to puts in front of a searcher.

    Two rules, both measured. The title has to contain the phrase people search
    for ("open source" and friends) and it has to contain the project name: the
    strongest long tail a page like ours owns is the repository's own name, and
    the surface copy Gemini writes for the search snippet often leaves it out
    ("Run AI models locally - C++ inference engine...", 06.12).
    """
    return _finalize_title(_raw_devto_title(record, generated), record)


def _finalize_title(title: str, record: dict[str, Any]) -> str:
    return _with_seo_phrase(_with_project_name(clean_text(title), record), record)


def _raw_devto_title(record: dict[str, Any], generated: dict[str, Any] | None = None) -> str:
    generated = _generated(record, generated)
    name = record_name(record)
    hook = _hook(record, generated).rstrip(".")
    seo_title = surface_field(generated, "seo_title")
    if 35 <= len(seo_title) <= 70:
        return seo_title
    generated_title = clean_text(generated.get("article_title") or "")
    generic = "what it does and why" in generated_title.lower()
    if generated_title and not generic and len(generated_title) <= 125:
        return generated_title
    if hook and not hook.lower().startswith(name.lower()):
        candidate = f"{name}: {hook[0].upper() + hook[1:] if len(hook) > 1 else hook.upper()}"
        if len(candidate) <= 125:
            return candidate
    if generated_title and not generic:
        return clip_text(generated_title, 125)
    return clip_text(f"{name}: a practical open-source breakdown", 125)


#: Phrases people actually type into Google when they look for a project like
#: ours. The title is the strongest ranking signal on the one surface that
#: compounds, and most of our titles carried none of them (owner 06.12).
_SEO_PHRASES = ("open source", "open-source", "self-hosted", "self hosted",
                "alternative", "vs ")


def _with_project_name(title: str, record: dict[str, Any]) -> str:
    """Put the repository name in front when the title left it out.

    Owner 06.12: half the articles had a query-shaped title with no project
    name in it, so a search for the repository found everyone else's page.
    Done only when the result still fits a title: a cut-off H1 helps nobody.
    """
    name = clean_text(record_name(record))
    if not name or not title or name.lower() in title.lower():
        return title
    prefix = f"{name}: "
    rest = title if not title[:1].islower() else title[:1].upper() + title[1:]
    candidate = prefix + rest
    return candidate if len(candidate) <= 80 else title


def _with_seo_phrase(title: str, record: dict[str, Any]) -> str:
    """Append "(open source)" when the title carries no searched phrase.

    Honest by construction: every project we publish *is* open source, so this
    adds a true word rather than a keyword. Skipped when it would push the
    title past dev.to's comfortable length or when a phrase is already there.
    """
    lowered = title.lower()
    if any(phrase in lowered for phrase in _SEO_PHRASES):
        return title
    if len(title) + len(" (open source)") > 80:
        return title
    return f"{title} (open source)"


def build_seo_description(record: dict[str, Any], generated: dict[str, Any] | None = None) -> str:
    """Meta description for the article page: 140-160 characters, plain words."""
    generated = _generated(record, generated)
    value = surface_field(generated, "seo_description") or _summary(record, generated)
    # A meta description that ends in "…" reads as a truncated snippet in
    # the search result, which is exactly the impression we are avoiding.
    # Cut on a sentence when possible, otherwise drop the ellipsis and end
    # on a whole word: Google truncates on its own, we do not hand it a stub.
    text = _sentences(value, 160) or clip_text(value, 160)
    return text.rstrip("… ").rstrip(",;:").strip()


def _strip_leading_h1(markdown: str) -> str:
    lines = markdown.strip().splitlines()
    if lines and lines[0].lstrip().startswith("# "):
        lines = lines[1:]
        while lines and not lines[0].strip():
            lines.pop(0)
    return "\n".join(lines).strip()


ARTICLE_SECTIONS = (
    "What it is", "Why it matters", "How it works", "Key features",
    "Quick start", "Getting started", "When not to use it",
    "Who should try it", "Verdict",
)


def normalize_article_markdown(text: Any) -> str:
    """Turn an LLM article into readable Markdown, even if it was flattened.

    Gemini sometimes returns one long line (``## What it is Horizon is ...``),
    and older saved surfaces were flattened by a whitespace-collapsing
    cleaner. Restore H2 headings, paragraph breaks and bullet lists so dev.to
    renders sections instead of a single block of text.
    """
    raw = str(text or "").replace("\\#\\#", "##").replace("\\#", "#")
    # Owner 11.11: Gemini's "### H3" subheadings were being flattened into
    # H2 by the next re.sub, so live dev.to articles had 11 H2 and zero H3.
    # Protect them with a token first, restore them after the H2 pass.
    raw = re.sub(r"\s+#{3}\s+", "\n\n@@H3@@ ", raw)
    # A heading marker must start its own line, with air around it.
    raw = re.sub(r"\s+#{2,3}\s+", "\n\n## ", raw)
    raw = re.sub(
        r"(?m)^(##\s*)(%s)\b[ \t]*" % "|".join(re.escape(x) for x in ARTICLE_SECTIONS),
        lambda m: f"\n\n## {m.group(2)}\n\n",
        raw,
    )
    # " - " separated feature lists become real Markdown bullets.
    raw = re.sub(r"\s+-\s+", "\n- ", raw)
    raw = re.sub(r"(?m)^(##[^\n]*)\n(?!\n)", r"\1\n\n", raw)
    raw = raw.replace("@@H3@@ ", "### ")
    lines = [line.rstrip() for line in raw.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def ensure_h3_subheadings(text: Any) -> str:
    """Guarantee at least two ``###`` subheadings in the long read.

    Owner 11.11: article 5008047 shipped with 11 H2 and no H3. Gemini is
    asked for H3 in NEWS_ARTICLE_STYLE, but when it omits them the article
    still has to satisfy the agreed structure. Purely structural: only
    heading levels change, no prose is written or invented here. H2 sections
    that are not one of the known article sections are per-story sections,
    so demoting two of them to H3 is the honest representation.
    """
    raw = str(text or "")
    if re.search(r"(?m)^###\s+\S", raw):
        return raw
    lines = raw.splitlines()
    standard = {section.lower() for section in ARTICLE_SECTIONS}
    standard |= {
        "what actually moved today", "the model watch", "rumours, clearly labelled",
        "odd finds and small tools", "what i would try this weekend",
        "where this leaves us", "migration and eval checklist for identifiers",
        "assessing failure modes and pre-flight telemetry",
    }
    candidates = [
        index for index, line in enumerate(lines)
        if line.startswith("## ") and line[3:].strip().lower() not in standard
    ]
    for index in candidates[:2]:
        lines[index] = "### " + lines[index][3:]
    return "\n".join(lines) if candidates else raw


#: Section head the requirements block is inserted under, and the heads it is
#: allowed to sit in front of - reading order, not decoration: a reader decides
#: whether they *can* run the thing before they read how to install it.
_REQUIREMENTS_HEAD = "## What you need"
_REQUIREMENTS_BEFORE = ("## Getting started", "## How to run", "## When not to use it",
                        "## Discuss")


def requirements_bullets(generated: dict[str, Any] | None) -> list[str]:
    """Facts about what running the project takes, or nothing at all.

    Owner 06.12: the sections describe the repository, but people search
    "how much VRAM does it need" and "does it run on Windows". The lines come
    from the per-surface call, which is instructed to return an empty list
    when the material does not state a requirement - an invented number is
    worse than a missing section.
    """
    surfaces = (generated or {}).get("surfaces") or {}
    raw = surfaces.get("devto_requirements") if isinstance(surfaces, dict) else None
    if not isinstance(raw, list):
        return []
    bullets: list[str] = []
    for item in raw:
        text = clean_text(item)
        if not text or len(text) > 160 or text in bullets:
            continue
        bullets.append(text)
        if len(bullets) == 4:
            break
    return bullets


def insert_requirements(markdown: str, bullets: list[str]) -> str:
    """Put "What you need" before the install steps.

    Idempotent: an article that already has the section is returned untouched,
    so re-publishing an edited piece cannot stack two of them.
    """
    text = str(markdown or "")
    if not bullets or _REQUIREMENTS_HEAD in text:
        return text
    block = "\n".join([_REQUIREMENTS_HEAD, ""] + [f"- {line}" for line in bullets]) + "\n\n"
    lowered = text.lower()
    for head in _REQUIREMENTS_BEFORE:
        index = lowered.find(head.lower())
        if index > 0:
            return text[:index] + block + text[index:]
    return text.rstrip() + "\n\n" + block


def build_devto_body(record: dict[str, Any], generated: dict[str, Any] | None = None) -> str:
    generated = _generated(record, generated)
    # dev.to publishes its own technical article. Telegraph keeps the shared
    # editorial breakdown, so the two indexed pages do not target the same
    # query — the SEO agent's cannibalization rule. When the per-surface
    # call is unavailable we fall back to the shared article rather than
    # publishing nothing.
    devto_body = surface_markdown(generated, "devto_body")
    markdown = normalize_article_markdown(
        _strip_leading_h1(str(devto_body or generated.get("article_markdown") or ""))
    )
    markdown = insert_requirements(markdown, requirements_bullets(generated))
    summary = _sentences(_summary(record, generated), 330)
    who = clip_text(generated.get("who_for"), 220)
    proof_bits = [
        f"⭐ {_fmt_num(record.get('stars'))} stars" if record.get("stars") is not None else "",
        f"🍴 {_fmt_num(record.get('forks'))} forks" if record.get("forks") is not None else "",
        clean_text(record.get("language") or ""),
        license_name(record),
    ]
    proof = " · ".join(bit for bit in proof_bits if bit)
    intro_lines = []
    if summary:
        intro_lines.append(f"> **TL;DR:** {summary}")
    if who:
        intro_lines.append(f"> **Best for:** {who}")
    if proof:
        intro_lines.append(f"> **Repository snapshot:** {proof}")
    intro_lines.append(
        f"> **Daily picks:** [Follow GitHub Open Source on Telegram]({TELEGRAM_CHANNEL_URL})"
    )
    links = []
    if public_telegram_link(record):
        links.append(f"- [Discuss this pick on Telegram]({telegram_cta_url(record)})")
    else:
        links.append(f"- [More open-source finds on Telegram]({TELEGRAM_CHANNEL_URL})")
    url = repo_url(record)
    if url:
        links.append(f"- [GitHub repository]({url})")
    breakdown = breakdown_url(record)
    if breakdown and breakdown != url:
        links.append(f"- [Full breakdown]({breakdown})")
    question = clip_text(
        generated.get("discussion_question") or "Would you use this in production? Why?",
        190,
    )
    footer = (
        "\n\n---\n\n## Discuss\n\n"
        f"{question}\n\n"
        + "\n".join(links)
        + "\n\n*Curated from the repository README and metadata. "
        "No hands-on test is claimed; evaluate it in a sandbox before production use.*\n"
    )
    intro = "\n".join(intro_lines).strip()
    # A rule after the TL;DR block and before the first H2 keeps the article
    # scannable: summary, body with real sections, then the discussion block.
    return (intro + "\n\n---\n\n" if intro else "") + markdown + footer


#: Names shorter than this are not searchable enough to link on: a project
#: called "go" or "ai" would match half the article.
_MIN_LINKABLE_NAME = 4
_WHERE_NEXT_HEADING = "## Where to go next"


_TLDR_PREFIX_RE = re.compile(r"^\s*(?:>\s*)?\*\*TL;DR:?\*\*\s*", re.I)


def news_article_description(markdown: str, limit: int = 155) -> str:
    """The meta description a search engine will show.

    08.12: dev.to builds it from the first paragraph, and our first paragraph
    starts with "> **TL;DR**" - so every snippet began with the label. The
    label is a reading aid on the page, not part of the sentence.
    """
    text = str(markdown or "")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", "---", "|", "```")):
            continue
        line = _TLDR_PREFIX_RE.sub("", line)
        line = re.sub(r"^>\s*", "", line)
        line = re.sub(r"[*_`>]+", "", line)
        line = " ".join(line.split())
        if len(line.split()) < 6:
            continue
        return clip_text(line, limit)
    return ""


_DUPLICATE_ADVERB_RE = re.compile(r"\b([A-Za-z]{4,}ly)\b")
# "very slowly, very slowly" is emphasis, not a slip: dropping the second word
# there would leave "very slowly, very". An intensifier in front of both copies
# means the writer meant it.
_ADVERB_INTENSIFIERS = frozenset(
    {"very", "really", "quite", "so", "too", "extremely", "more", "most", "less", "as", "that"}
)


def fix_repeated_adverb(markdown: str) -> str:
    """Drop an adverb said twice in one sentence.

    08.12, live article: "dynamically swapping expert weights from system
    memory dynamically". Only the second occurrence of the SAME "-ly" word in
    the same sentence is removed, and only outside code fences, so the fix
    cannot rewrite normal prose.
    """
    out: list[str] = []
    in_code = False
    for line in str(markdown or "").splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            out.append(line)
            continue
        if in_code or not line.strip():
            out.append(line)
            continue
        fixed_sentences = []
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            seen: set[str] = set()
            kept: list[str] = []
            for word in sentence.split(" "):
                core = word.strip(r""".,;:!?"'()[]""").lower()
                if _DUPLICATE_ADVERB_RE.fullmatch(core):
                    previous = kept[-1].strip(r""".,;:!?"'()[]""").lower() if kept else ""
                    if core in seen and previous not in _ADVERB_INTENSIFIERS:
                        continue
                    seen.add(core)
                kept.append(word)
            fixed_sentences.append(" ".join(kept))
        out.append(" ".join(fixed_sentences))
    return "\n".join(out)


_ARTICLE_BEFORE_NUMBER_RE = re.compile(r"\b(an?)(\s+)(\d[\d,]*(?:\.\d+)?)")
_NUMBER_WORDS = {
    0: "zero", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six",
    7: "seven", 8: "eight", 9: "nine", 10: "ten", 11: "eleven", 12: "twelve",
    13: "thirteen", 14: "fourteen", 15: "fifteen", 16: "sixteen",
    17: "seventeen", 18: "eighteen", 19: "nineteen",
}
_TENS_WORDS = {
    2: "twenty", 3: "thirty", 4: "forty", 5: "fifty", 6: "sixty",
    7: "seventy", 8: "eighty", 9: "ninety",
}


def _first_spoken_word(number: str) -> str:
    """The first word a reader hears for a written number ("180" -> "one")."""
    digits = number.split(".")[0].replace(",", "")
    if not digits.isdigit():
        return ""
    value = int(digits)
    if value < 20:
        return _NUMBER_WORDS[value]
    if value < 100:
        return _TENS_WORDS[value // 10]
    if value < 1000:
        return _NUMBER_WORDS[value // 100]
    for chunk, scale in ((1_000_000, 10**9), (1_000, 1_000_000)):
        if value < scale:
            return _first_spoken_word(str(value // chunk)) or "one"
    return "one"  # "a billion", "a trillion" - the scale word leads


def fix_indefinite_article(markdown: str) -> str:
    """Pick ``a``/``an`` by the sound of the number that follows it.

    08.12, live article: "instead of forcing an 180B parameter model".
    "180" is spoken "one hundred eighty", so it takes "a"; "8B" and "18B"
    keep "an". Only article+number pairs are touched, never "an hour".
    """
    out: list[str] = []
    in_code = False
    for line in str(markdown or "").splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            out.append(line)
            continue
        if in_code or not line.strip():
            out.append(line)
            continue

        def repair(match: re.Match[str]) -> str:
            digits = match.group(3).split(".")[0].replace(",", "")
            # "1100" is read both ways ("eleven hundred", "one thousand one
            # hundred"), so the article there is not ours to judge.
            if digits.isdigit() and 1100 <= int(digits) <= 1999 and int(digits) % 100 == 0:
                return match.group(0)
            first = _first_spoken_word(match.group(3))
            if not first:
                return match.group(0)
            wants_an = first.startswith(("eigh", "eleven"))
            return ("an" if wants_an else "a") + match.group(2) + match.group(3)

        out.append(_ARTICLE_BEFORE_NUMBER_RE.sub(repair, line))
    return "\n".join(out)


def news_article_title(title: str, brief: dict[str, Any] | None = None) -> str:
    """Lead a news article title with the model names people search for.

    Owner 06.12: the brief articles are the longest text we publish on dev.to
    and the ones with a real query behind them ("Qwen4-35B-A3B memory
    requirements" is searched; "Navigating Qwen4-35B-A3B, Apple Neural Engine
    Bypasses, and New Open Weights" is not). The identifiers come from the
    brief's own ``models`` list, so nothing is invented.
    """
    from .news import brief_exact_names  # noqa: PLC0415 - avoids a cycle

    clean_title = clean_text(title)
    # 08.12: the dev.to title led with Qwen4-35B-A3B while no story of that
    # brief covered it - the same false label the card carried. Only names a
    # reader can find inside the brief may lead a title.
    names = [clean_text(name) for name in brief_exact_names(brief or {}) if clean_text(name)]
    if not clean_title or not names:
        return clean_title
    lowered = clean_title.lower()
    # Any identifier already in the title ends the question, including one the
    # strict list dropped: prepending another name would give the H1 two of them.
    from .news import brief_model_names as _all_names  # noqa: PLC0415

    if any(name.lower() in lowered for name in (_all_names(brief or {}) or names)):
        return clean_title
    rest = clean_title[0].upper() + clean_title[1:]
    # Two names only while the result stays readable: a title is clicked, not
    # matched keyword by keyword. dev.to truncates at 120, and a cut-off title
    # is worse than a plain one.
    for lead in (" + ".join(names[:2]), names[0]):
        candidate = f"{lead}: {rest}"
        if len(candidate) <= 100:
            return candidate
    return clean_title


def related_devto_articles(
    markdown: str, records: Iterable[dict[str, Any]], limit: int = 3
) -> list[tuple[str, str]]:
    """Our own write-ups about projects this article names.

    The brief carries no repository URLs, so the honest links we can add are
    the ones we already own: an article that mentions llm.asm should point at
    the llm.asm write-up instead of leaving the reader with nothing. Only a
    name that literally appears in the text is linked.
    """
    text = str(markdown or "")
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    for record in records or []:
        if not isinstance(record, dict):
            continue
        name = clean_text(record.get("name") or record.get("full_name") or "")
        url = str((((record.get("articles") or {}).get("devto") or {}).get("url")) or "")
        if len(name) < _MIN_LINKABLE_NAME or not url.startswith("https://") or name in seen:
            continue
        if not re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text, flags=re.I):
            continue
        seen.add(name)
        found.append((name, url))
        if len(found) >= limit:
            break
    return found


def with_news_links(
    markdown: str,
    records: Iterable[dict[str, Any]] | None = None,
    *,
    channel_url: str = TELEGRAM_CHANNEL_URL,
) -> str:
    """Give the brief article somewhere to go.

    Owner 06.12, reading the live profile: the 27 news articles on dev.to have
    **not one outbound link** - no repository, no channel, nothing. A reader
    who finishes 1 000 words about a model has no next step, and the page
    passes no signal to anything we own. Idempotent: re-publishing an edited
    article does not stack a second copy of the block.
    """
    text = str(markdown or "").rstrip()
    if _WHERE_NEXT_HEADING in text:
        return text
    links: list[str] = []
    # Owner 07.12, reading the live brief: the closing paragraph already sent
    # the reader to the channel, and the block repeated that link 200 words
    # later. Two identical invitations are not a call to action, they are
    # noise - so the block adds only what the article is missing.
    channel_missing = not _mentions_channel(text, channel_url)
    if channel_missing:
        links.append(f"- [More open-source picks on Telegram]({channel_url})")
    for name, url in related_devto_articles(text, list(records or [])):
        links.append(f"- [{name} — our write-up]({url})")
    if not links:
        # The brief already points somewhere: an empty "next" heading would be
        # worse than no heading at all.
        return text
    if channel_missing and len(links) == 1:
        links.append("- Seen a tool worth featuring? Suggest it in the comments.")
    return text + "\n\n" + _WHERE_NEXT_HEADING + "\n\n" + "\n".join(links) + "\n"


def _mentions_channel(text: str, channel_url: str) -> bool:
    """Whether the article already links the channel, in any spelling."""
    def bare(value: str) -> str:
        lowered = value.strip().lower().rstrip("/")
        for prefix in ("https://", "http://"):
            if lowered.startswith(prefix):
                lowered = lowered[len(prefix):]
        return lowered

    needle = bare(channel_url)
    return bool(needle) and needle in bare(text)
