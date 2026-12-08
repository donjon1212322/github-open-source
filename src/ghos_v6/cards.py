"""Production card renderer for the adopted v6 design system.

Primary: Editorial Daily. Neon Terminal is used only for CLI/TUI
projects. Glass Aurora is reserved for AI Brief. The Sunday digest uses
an Editorial "Sunday Edition" variant.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .gate import parse_dt

W, H = 1200, 630
BRAND = "@GitHub_Open_Source"
ICON_DIR = Path(__file__).resolve().parent / "assets" / "icons"
_ICON_CACHE: dict[tuple[str, int], Image.Image | None] = {}

# GitHub's language names → Simple Icons slugs (files were baked into
# assets/icons at build time; runtime never touches the network).
_LANGUAGE_ICONS = {
    "rust": "rust", "python": "python", "typescript": "typescript",
    "javascript": "javascript", "go": "go", "c++": "cplusplus", "c": "c",
    "java": "openjdk", "swift": "swift", "php": "php",
    "ruby": "ruby", "shell": "gnubash", "bash": "gnubash", "html": "html5",
    "css": "css", "c#": "sharp",
    "objective-c": "apple",
    "kotlin": "kotlin", "zig": "zig", "lua": "lua", "dart": "dart",
    "scala": "scala", "elixir": "elixir", "haskell": "haskell", "r": "r",
    "julia": "julia", "perl": "perl", "vue": "vuedotjs", "svelte": "svelte",
}
# topic → stack icon, so a card can show "what is inside" without a changelog
_STACK_ICONS = {
    "docker": "docker", "kubernetes": "kubernetes", "postgresql": "postgresql",
    "postgres": "postgresql", "sqlite": "sqlite", "redis": "redis",
    "mongodb": "mongodb", "react": "react", "nodejs": "nodedotjs",
    "node": "nodedotjs", "deno": "deno", "bun": "bun", "tailwindcss": "tailwindcss",
    "nextjs": "nextdotjs", "vite": "vite", "webpack": "webpack",
    "terraform": "terraform", "ansible": "ansible", "nginx": "nginx",
    "graphql": "graphql", "prisma": "prisma", "supabase": "supabase",
    "firebase": "firebase", "electron": "electron", "tauri": "tauri",
    "flutter": "flutter", "gtk": "gtk", "qt": "qt", "opencv": "opencv",
    "pytorch": "pytorch", "tensorflow": "tensorflow", "numpy": "numpy",
    "pandas": "pandas", "fastapi": "fastapi", "django": "django", "flask": "flask",
    "spring": "spring", "dotnet": "dotnet", "laravel": "laravel", "rails": "rubyonrails",
}
# Human labels for the stack row: a card shows "K8s", never "Kubernetes".
_STACK_LABELS = {
    "kubernetes": "K8s", "postgresql": "Postgres", "tailwindcss": "Tailwind",
    "nextjs": "Next.js", "nodejs": "Node", "node": "Node", "vuedotjs": "Vue",
    "rubyonrails": "Rails", "graphql": "GraphQL", "nodemon": "Node", "dotnet": ".NET",
    "mongodb": "MongoDB", "tensorflow": "TensorFlow", "openjdk": "Java",
}
_FONT_DIRS = [
    Path("/usr/share/fonts/truetype/dejavu"),
    Path("/usr/share/fonts/truetype/liberation"),
    Path("/usr/share/fonts/truetype/liberation2"),
    Path("/usr/share/fonts/truetype/freefont"),
    Path("/usr/share/fonts/truetype/noto"),
    Path("/usr/local/share/fonts"),
]
_FONT_FILES = {
    ("sans", False): ["DejaVuSans.ttf", "LiberationSans-Regular.ttf"],
    ("sans", True): ["DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"],
    ("serif", False): ["DejaVuSerif.ttf", "LiberationSerif-Regular.ttf"],
    ("serif", True): ["DejaVuSerif-Bold.ttf", "LiberationSerif-Bold.ttf"],
    ("mono", False): ["DejaVuSansMono.ttf", "LiberationMono-Regular.ttf"],
    ("mono", True): ["DejaVuSansMono-Bold.ttf", "LiberationMono-Bold.ttf"],
    ("serif-condensed", True): ["DejaVuSerifCondensed-Bold.ttf", "LiberationSerif-Bold.ttf"],
}
_FONT_CACHE: dict[tuple[str, int, bool], object] = {}


def _slug_file(kind: str, name: str, sub: str = "") -> Path:
    safe = name.replace("+", "p").replace("#", "s").replace(".", "_")
    return ICON_DIR / sub / f"{kind}_{safe}.png" if sub else ICON_DIR / f"{kind}_{safe}.png"


def load_brand_icon(name: str, size: int) -> Image.Image | None:
    """Brand icon for a language/tool, or None when we have no artwork."""
    key = (f"brand:{name}", size)
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    path = _slug_file("brand", name)
    icon: Image.Image | None = None
    if path.exists():
        try:
            icon = Image.open(path).convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
        except OSError:
            icon = None
    _ICON_CACHE[key] = icon
    return icon


def load_colour_icon(name: str, size: int) -> Image.Image | None:
    """Brand icon in its own brand colour (already darkened for cream paper)."""
    key = (f"colour:{name}", size)
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    path = _slug_file("brand", name, sub="colour")
    icon: Image.Image | None = None
    if path.exists():
        try:
            icon = Image.open(path).convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
        except OSError:
            icon = None
    _ICON_CACHE[key] = icon
    return icon or load_brand_icon(name, size)


def load_ui_icon(name: str, size: int) -> Image.Image | None:
    """Hand-drawn system icon (star, fork, people, license, clock, trend)."""
    key = (f"ui:{name}", size)
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    path = _slug_file("ui", name)
    icon: Image.Image | None = None
    if path.exists():
        try:
            icon = Image.open(path).convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
        except OSError:
            icon = None
    _ICON_CACHE[key] = icon
    return icon


def language_icon(language: str, size: int) -> Image.Image | None:
    slug = _LANGUAGE_ICONS.get(str(language or "").strip().lower())
    return load_brand_icon(slug, size) if slug else None


def stack_icons(candidate: dict[str, Any], limit: int = 4) -> list[tuple[str, Image.Image]]:
    """Best-effort "built with" row: language first, then detected tools."""
    return [(label, icon) for label, _slug, icon, _colour in stack_entries(candidate, limit)]


def _language_slug(language: str) -> str:
    return _LANGUAGE_ICONS.get(str(language or "").strip().lower(), "")


def _code_badge(code: str, size: int) -> Image.Image:
    """Typographic chip for a language nobody has drawn a logo for.

    Lean and Assembly have no Simple Icons mark, and borrowing a neighbour's
    logo (AssemblyScript for "Assembly") would be a claim the project does not
    make. The chip repeats the language's own short name in the card's ink, the
    same way the hero falls back to a monogram - honest, and it means the stack
    row still appears on those four cards.
    """
    key = (f"code:{code}", size)
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached
    badge = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    painter = ImageDraw.Draw(badge)
    _rounded(painter, (0, 0, size - 1, size - 1), max(3, size // 7), fill="#b3342a")
    font = _fit(painter, code, "serif", int(size * 0.58), size - 6, True, 8)
    painter.text((size / 2, size / 2 - 1), code, font=font, fill="#f7efde", anchor="mm")
    _ICON_CACHE[key] = badge
    return badge


def stack_entries(
    candidate: dict[str, Any], limit: int = 4, size: int = 34
) -> list[tuple[str, str, Image.Image, Image.Image | None]]:
    """``[(label, slug, ink_icon, colour_icon)]`` for the stack row.

    Owner 06.12: "в большинстве постов иконок просто нет". The row was drawn
    only when it had two entries, and the only reliable entry used to be the
    primary language - so 73 of 96 cards showed nothing at all. The card now
    reads GitHub's own language breakdown (bytes per language), which gives a
    real second and third entry for almost every repository, and only then
    falls back to tools named in the description or the topics.
    """
    seen: set[str] = set()
    found: list[tuple[str, str, Image.Image, Image.Image | None]] = []

    def add(label: str, slug: str, badge: str = "") -> None:
        key = slug or (f"code:{badge}" if badge else "")
        if not key or key in seen or len(found) >= limit:
            return
        icon = load_brand_icon(slug, size) if slug else None
        if icon is None and badge:
            icon = _code_badge(badge, size)
        if icon is not None:
            seen.add(key)
            found.append((label, key, icon, load_colour_icon(slug, size) if slug else None))

    language = str(candidate.get("language") or "").strip()
    # The primary language always gets a slot: a real mark when we have one,
    # its own short name otherwise.
    if language:
        add(language, _language_slug(language), _lang_code(language))
    # GitHub's own breakdown: honest evidence of what else is inside.
    breakdown = candidate.get("languages")
    if isinstance(breakdown, dict):
        ordered = sorted(breakdown.items(), key=lambda item: -int(item[1] or 0))
        for name, _bytes in ordered:
            add(str(name), _language_slug(str(name)))
    haystack = " ".join(
        [str(candidate.get("description") or ""), " ".join(candidate.get("topics") or [])]
    ).lower()
    for key, slug in _STACK_ICONS.items():
        if key in haystack:
            add(_STACK_LABELS.get(key, key.capitalize()), slug)
    return found


def _glyph_safe(text: str, font) -> str:
    """Replace characters this font cannot draw (em dash in Liberation, emoji).

    Drawing an unsupported character produces a hollow tofu box, which reads
    as a placeholder bug on a printed card.
    """
    if not text:
        return text
    return "".join(ch if ch.isspace() or _has_glyph(font, ch) else "-" for ch in text)


def _has_glyph(font, char: str) -> bool:
    """True when the font actually has a glyph for ``char``.

    DejaVu/Liberation cover Latin and punctuation but not emoji; drawing
    an unsupported character silently produces a hollow box on the card.
    """
    if not char:
        return True
    try:
        mask = font.getmask(char)
        reference = font.getmask("\uffff")
        # DejaVu draws the same hollow "missing glyph" box for every
        # character it does not have, so identical pixels mean "no glyph".
        return mask.size != reference.size or mask.getbbox() != reference.getbbox()
    except Exception:  # noqa: BLE001
        return False


def _text_font(kind: str, size: int, bold: bool, text: str):
    """Pick the requested font, but never one that boxes out characters."""
    font = _font(kind, size, bold)
    if all(_has_glyph(font, ch) for ch in text if not ch.isspace()):
        return font
    for fallback_kind in ("sans", "mono", "serif"):
        candidate = _font(fallback_kind, size, bold)
        if all(_has_glyph(candidate, ch) for ch in text if not ch.isspace()):
            return candidate
    return font


def _font(kind: str = "sans", size: int = 32, bold: bool = False):
    cached = _FONT_CACHE.get((kind, size, bold))
    if cached is not None:
        return cached
    for directory in _FONT_DIRS:
        for filename in _FONT_FILES.get((kind, bold), []):
            path = directory / filename
            if path.exists():
                _FONT_CACHE[(kind, size, bold)] = ImageFont.truetype(str(path), size)
                return _FONT_CACHE[(kind, size, bold)]
    try:
        fallback = ImageFont.load_default(size=size)
    except TypeError:
        fallback = ImageFont.load_default()
    _FONT_CACHE[(kind, size, bold)] = fallback
    return fallback


def _fit(draw: ImageDraw.ImageDraw, text: str, kind: str, size: int, max_width: int, bold: bool = True, minimum: int = 30):
    current = size
    while current > minimum and draw.textlength(text, font=_font(kind, current, bold)) > max_width:
        current -= 4
    return _font(kind, current, bold)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: int, max_lines: int = 3) -> list[str]:
    """Greedy word wrap that never invents a trailing ellipsis.

    Callers that must not lose words should use ``_fit_block``, which
    shrinks the font instead of cutting the sentence.
    """
    words = str(text or "").split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if draw.textlength(candidate, font=font) <= max_width:
            current = candidate
            continue
        if current:
            lines.append(current)
            if len(lines) >= max_lines:
                return lines
        current = word
    if current and len(lines) < max_lines:
        lines.append(current)
    return lines


def _fits(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> bool:
    return all(draw.textlength(word, font=font) <= max_width for word in str(text or "").split())


def _fit_block(
    draw: ImageDraw.ImageDraw,
    text: str,
    kind: str,
    size: int,
    max_width: int,
    max_lines: int,
    bold: bool = True,
    minimum: int = 18,
) -> tuple[object, list[str]]:
    """Find the largest font size that fits ``text`` in full.

    Unlike ``_wrap`` this never truncates: it reduces the type size
    until every word fits inside ``max_lines``.  A headline that ends
    in "…" reads like an unfinished sentence and performs badly in a
    feed, so the card must either show the whole line or the caller
    must hand over shorter copy (``card_hook``).
    """
    text = " ".join(str(text or "").split())
    current = size
    while current >= minimum:
        font = _font(kind, current, bold)
        if _fits(draw, text, font, max_width):
            lines = _wrap(draw, text, font, max_width, max_lines + 1)
            if len(lines) <= max_lines:
                return font, lines
        current -= 2
    font = _font(kind, minimum, bold)
    lines = _wrap(draw, text, font, max_width, max_lines + 1)
    if len(lines) <= max_lines:
        return font, lines
    # Last resort: drop whole trailing phrases at a clause boundary so
    # the card never shows a chopped word or a dangling "…".
    words = text.split()
    while len(words) > 3:
        words = words[:-1]
        trimmed = " ".join(words).rstrip(" ,;:.—-")
        lines = _wrap(draw, trimmed, font, max_width, max_lines + 1)
        if len(lines) <= max_lines:
            return font, lines
    return font, _wrap(draw, " ".join(words), font, max_width, max_lines)


_TRANSLITERATE = {
    "—": "-", "–": "-", "‑": "-", "−": "-", "’": "'", "‘": "'",
    "“": '"', "”": '"', "…": "", "×": "x", "•": "-",
}


def _ascii_safe(text: str) -> str:
    """Replace typographic characters the mono font cannot draw."""
    result = str(text or "")
    for source, target in _TRANSLITERATE.items():
        result = result.replace(source, target)
    # drop any remaining non-Latin-1 symbol that would render as a box
    return "".join(ch if ord(ch) < 0x2500 or ch.isascii() else " " for ch in result)


def _short_copy(text: str, limit: int) -> str:
    """Trim ``text`` to ``limit`` characters at a clause boundary.

    Used only when the model did not supply dedicated short copy.  It
    prefers cutting on a comma/dash/dot so the result reads as a
    complete thought rather than a chopped sentence, and never adds
    an ellipsis.
    """
    text = " ".join(str(text or "").split()).rstrip(" .,;:…")
    if len(text) <= limit:
        return text
    # A comma clause is usually the most natural place to stop ("Run
    # documents and slides on your own hardware", not "…on your own").
    # Look slightly past the limit so a comma sitting exactly at the
    # boundary still counts, but never return more than ``limit`` chars.
    window = text[: limit + 2]
    for separator in (", ", "; ", ": ", " — ", ". "):
        cut = window.rfind(separator)
        if cut > 0 and len(text[:cut]) >= limit * 0.6:
            return text[:cut].rstrip(" ,;:.—-")
    cut = window.rfind(" ")
    return (window[:cut] if cut > 0 else window).rstrip(" ,;:.—-")


def _rounded(draw, box, radius, fill=None, outline=None, width=1):
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def _pill(draw, x, y, text, foreground, background, font=None, pad=13, outline=None):
    font = font or _font("sans", 20, True)
    width = int(draw.textlength(text, font=font) + 2 * pad)
    _rounded(draw, (x, y, x + width, y + 38), 19, fill=background, outline=outline, width=2 if outline else 1)
    draw.text((x + pad, y + 8), text, font=font, fill=foreground)
    return width + 10


def _lang_code(language: str) -> str:
    mapping = {
        "Python": "Py",
        "TypeScript": "TS",
        "JavaScript": "JS",
        "Go": "Go",
        "Rust": "Rs",
        "Kotlin": "Kt",
        "Java": "Java",
        "C++": "C++",
        "C#": "C#",
        "Shell": "Sh",
        "Ruby": "Rb",
        "PHP": "PHP",
        "Swift": "Sw",
        # Languages with no artwork of their own: the monogram and the stack
        # chip carry the name instead of a borrowed logo.
        "Lean": "Ln",
        "Assembly": "Asm",
        "Objective-C": "ObjC",
        "HTML": "H5",
        "CSS": "CS",
        "C": "C",
    }
    return mapping.get(language, (language or "OS")[:2].upper())


def _fmt(value: Any) -> str:
    try:
        number = int(float(value or 0))
    except (TypeError, ValueError):
        return str(value or "0")
    if number >= 1_000_000:
        return f"{number / 1_000_000:.1f}M".replace(".0", "")
    if number >= 10_000:
        return f"{number / 1_000:.1f}k".replace(".0", "")
    return f"{number:,}"


def _freshness(candidate: dict[str, Any]) -> str:
    pushed = parse_dt(candidate.get("pushed_at") or candidate.get("updated_at"))
    if not pushed:
        return "active repository"
    days = max(0, (datetime.now(timezone.utc) - pushed).days)
    if days == 0:
        return "commit today"
    if days == 1:
        return "commit yesterday"
    if days < 30:
        return f"commit {days} days ago"
    if days < 365:
        return f"commit {max(1, days // 30)} months ago"
    return f"commit {days // 365} years ago"


def _license(candidate: dict[str, Any]) -> str:
    lic = candidate.get("license")
    if isinstance(lic, dict):
        return str(lic.get("spdx_id") or lic.get("name") or "—")
    return str(lic or "—")


def _is_terminal(candidate: dict[str, Any], generated: dict[str, Any]) -> bool:
    topics = {str(topic).lower() for topic in candidate.get("topics") or []}
    category = str(generated.get("category") or "").lower()
    return bool(topics & {"cli", "tui", "terminal", "shell", "command-line", "command-line-tool"}) or any(
        token in category for token in ("cli", "tui", "terminal")
    )


_TITLE_MAX_W = 752  # 56 → 808: leaves a gutter before the hero mark at 824
HERO_BOX = (824, 176, 1176, 396)  # ink-safe area of the brand mark


def _condensed_text(
    image: Any,
    xy: tuple[int, int],
    text: str,
    font,
    fill: str,
    max_width: int,
    *,
    min_scale: float = 0.62,
) -> None:
    """Draw ``text`` horizontally condensed so it never crosses the hero mark.

    Shrinking the type size to fit a 40-character repository name would make
    it unreadable, so past a point we squeeze the glyphs instead of the size.
    """
    width = int(font.getlength(text))
    if width <= max_width:
        image.text(xy, text, font=font, fill=fill)
        return
    scale = max(min_scale, max_width / width)
    mask = Image.new("L", (max(width, 1), int(font.size * 1.5)), 0)
    ImageDraw.Draw(mask).text((0, 0), text, font=font, fill=255)
    mask = mask.crop(mask.getbbox())
    target_w = int(mask.width * scale)
    scaled = mask.resize((target_w, mask.height), Image.Resampling.LANCZOS)
    if scaled.width > max_width:
        scaled = scaled.crop((0, 0, max_width, scaled.height))
    ink = Image.new("RGBA", scaled.size, fill)
    image.paste(ink, xy, scaled)


def _stack_label(label: str) -> str:
    """Row labels are lowercase tool names by convention; single letters stay caps."""
    text = label.strip()
    if len(text) <= 1:
        return text.upper()
    return text if not text.isupper() else text


def _draw_stack_row(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    candidate: dict[str, Any],
    *,
    right_limit: int,
    top: int = 412,
    size: int = 32,
) -> None:
    """Language + tools, in brand colour, kept inside the right rule.

    Degrades in three steps so a 4-item stack never collides with the page
    edge: full labels → shorter labels → icons only.
    """
    entries = stack_entries(candidate, limit=4, size=size)
    # An empty row is the only reason to draw nothing. The old guard demanded
    # two entries, which is why most cards showed no stack at all (owner 06.12).
    if not entries:
        return
    font = _font("sans", 15, True)
    gaps = {"icon_text": 7, "item": 30, "icon_only": 16}
    plans: list[tuple[str, Image.Image]] = []
    for limit_chars in (None, 8, 0):
        cursor = 62
        plans = []
        for label, _slug, ink, colour in entries:
            text = _stack_label(label)
            if limit_chars == 0:
                plans.append(("", colour or ink))
                cursor += size + gaps["icon_only"]
                continue
            if limit_chars is not None:
                text = text[:limit_chars]
            width = int(draw.textlength(text, font=font)) if text else 0
            plans.append((text, colour or ink))
            cursor += size + (gaps["icon_text"] + width + gaps["item"] if text else gaps["icon_only"])
        if cursor - gaps["item"] <= right_limit:
            break
    cursor = 62
    for text, glyph in plans:
        image.paste(glyph, (cursor, top), glyph)
        if text:
            draw.text((cursor + size + gaps["icon_text"], top + 9), text, font=font, fill="#4a4a4a")
            cursor += size + gaps["icon_text"] + int(draw.textlength(text, font=font)) + gaps["item"]
        else:
            cursor += size + gaps["icon_only"]


def render_editorial_card(
    candidate: dict[str, Any],
    generated: dict[str, Any],
    output_path: Path,
    *,
    issue_number: int | None = None,
) -> Path:
    image = Image.new("RGB", (W, H), (247, 239, 222))
    draw = ImageDraw.Draw(image)
    date_line = datetime.now(timezone.utc).strftime("%A · %B %d, %Y").upper()
    issue = f"No. {issue_number}" if issue_number else "OPEN SOURCE FILE"
    draw.text((600, 36), "THE OPEN SOURCE DAILY", font=_font("serif", 34, True), fill="#1b1710", anchor="ma")
    draw.line((55, 92, 1145, 92), fill="#1b1710", width=4)
    draw.line((55, 103, 1145, 103), fill="#b3342a", width=3)
    draw.text((58, 116), date_line, font=_font("sans", 18, True), fill="#5c5c5c")
    # 24 px serif renders ~20 px per character in caps: 300 px is not enough
    # for "OPEN SOURCE FILE" and the label would cross the right rule.
    issue_font = _fit(draw, issue, "serif", 24, 470, True, 14)
    draw.text((1142, 112), issue, font=issue_font, fill="#b3342a", anchor="ra")
    kicker = "HIDDEN GEM FILE" if candidate.get("is_hidden_gem") else "PROJECT FILE"
    draw.text((58, 145), kicker, font=_font("sans", 17, True), fill="#b3342a")

    name = str(candidate.get("name") or "Open Source Project")
    title_font = _fit(draw, name, "serif", 104, 720, True, 44)
    # The hero mark starts at x=824; a 44 px fallback would still cross it,
    # so long names condense horizontally instead of shrinking to nothing.
    if draw.textlength(name, font=title_font) > _TITLE_MAX_W:
        _condensed_text(image, (56, 165), name, title_font, "#17130d", _TITLE_MAX_W)
    else:
        draw.text((56, 165), name, font=title_font, fill="#111111")

    hook = _short_copy(
        str(generated.get("card_hook") or generated.get("hook") or candidate.get("description") or ""),
        74,
    )
    subline = _short_copy(
        str(generated.get("card_subline") or generated.get("summary") or candidate.get("description") or ""),
        150,
    )

    # Deterministic vertical layout: the copy block must fit between the
    # project name and the stats rule (y=462) without overlaps or dead
    # strips, whatever the name length does to the title size.  When a
    # "built with" row is present the copy band gives up its space.
    stack = stack_icons(candidate, limit=4)
    # Owner 06.12: one honest icon beats an empty row. A lone primary
    # language still tells the reader what the project is written in.
    has_stack = len(stack) >= 1
    band_top = 165 + int(title_font.size * 1.26) + 10
    band_bottom = 398 if has_stack else 452
    hook_font = sub_font = None
    hook_lines: list[str] = []
    sub_lines: list[str] = []
    for hook_size in (40, 38, 36, 34, 32, 30, 28, 26):
        for sub_size in (25, 24, 23, 22, 21, 20, 19, 18):
            h_font = _font("serif", hook_size, True)
            s_font = _font("sans", sub_size, False)
            h_lines = _wrap(draw, hook, h_font, 720, 3)
            s_lines = _wrap(draw, subline, s_font, 705, 3)
            h_h = len(h_lines) * int(hook_size * 1.22)
            s_h = len(s_lines) * int(sub_size * 1.32)
            if band_top + h_h + 12 + s_h <= band_bottom and len(h_lines) <= 2 and len(s_lines) <= 2:
                hook_font, sub_font = h_font, s_font
                hook_lines, sub_lines = h_lines, s_lines
                break
        if hook_font:
            break
    if not hook_font:
        hook_font, hook_lines = _fit_block(draw, hook, "serif", 26, 720, 2, minimum=20)
        sub_font, sub_lines = _fit_block(draw, subline, "sans", 18, 705, 2, bold=False, minimum=15)

    hook_height = len(hook_lines) * int(hook_font.size * 1.22)  # type: ignore[union-attr]
    sub_height = len(sub_lines) * int(sub_font.size * 1.32)  # type: ignore[union-attr]
    # Spread any leftover room between the two blocks instead of leaving
    # a dead strip above the stats rule on short names.
    # Copy sits directly under the name: reading order matters more than
    # filling the band. Any leftover space stays above the stats rule,
    # which acts as the visual anchor of the lower half.
    # Without a stack row the band has spare height; push the copy down a
    # little so the gap above the stats rule does not read as a mistake.
    if not has_stack:
        leftover = band_bottom - (band_top + hook_height + 12 + sub_height)
        y_offset = int(min(46, max(0, leftover) * 0.36))
    else:
        y_offset = 0
    y = band_top + y_offset
    for index, line in enumerate(hook_lines):
        color = "#b3342a" if index == len(hook_lines) - 1 and len(hook_lines) > 1 else "#393126"
        draw.text((62, y), line, font=hook_font, fill=color)  # type: ignore[arg-type]
        y += int(hook_font.size * 1.22)  # type: ignore[union-attr]
    y += 12
    for line in sub_lines:
        draw.text((62, y), line, font=sub_font, fill="#4a4a4a")
        y += int(sub_font.size * 1.32)  # type: ignore[union-attr]

    language = str(candidate.get("language") or "Open Source")
    # Real brand mark, no decorative ring. Falls back to the typographic
    # monogram when we have no artwork for the language.
    icon = language_icon(language, 176)
    if icon is not None:
        image.paste(icon, (1000 - 88, 184), icon)
        draw.text(
            (1000, 388),
            language.upper(),
            font=_fit(draw, language.upper(), "sans", 19, 190, True, 12),
            fill="#1b1710",
            anchor="ma",
        )
    else:
        # No artwork: a typographic monogram, ringless like the real marks.
        # Rules as a frame, ink badge on top — no circle anywhere.
        code = _lang_code(language)
        draw.line((880, 214, 1120, 214), fill="#b3342a", width=3)
        draw.line((880, 338, 1120, 338), fill="#b3342a", width=3)
        mono_font = _fit(draw, code, "serif", 76, 150, True, 46)
        badge_w = int(draw.textlength(code, font=mono_font)) + 44
        badge_h = int(mono_font.size * 1.36)
        _rounded(draw, (1000 - badge_w // 2, 276 - badge_h // 2, 1000 + badge_w // 2, 276 + badge_h // 2), 6, fill="#b3342a")
        draw.text((1000, 276), code, font=mono_font, fill="#f7efde", anchor="mm")
        draw.text(
            (1000, 362),
            language.upper(),
            font=_fit(draw, language.upper(), "sans", 17, 190, True, 12),
            fill="#1b1710",
            anchor="ma",
        )

    # "Built with" row: language + tools detected from topics/description.
    if has_stack:
        _draw_stack_row(image, draw, candidate, right_limit=1140)
        draw.line((55, 460, 1145, 460), fill="#cdbfa6", width=3)

    y = 492
    draw.line((55, y, 1145, y), fill="#1b1710", width=3)
    stats = [
        ("star", "STARS", _fmt(candidate.get("stars") or candidate.get("stargazers_count"))),
        ("fork", "FORKS", _fmt(candidate.get("forks") or candidate.get("forks_count"))),
        ("people", "CONTRIB", _fmt(candidate.get("contributors_count")) if candidate.get("contributors_count") else "—"),
        ("license", "LICENSE", _license(candidate)),
    ]
    for index, (glyph_name, label, value) in enumerate(stats):
        x = 70 + index * 275
        glyph = load_ui_icon(glyph_name, 20)
        if glyph is not None:
            image.paste(glyph, (x, y + 19), glyph)
            label_x = x + 28
        else:
            label_x = x
        draw.text((label_x, y + 17), label, font=_font("sans", 18, True), fill="#5c5c5c")
        value_font = _fit(draw, str(value), "serif", 35, 220, True, 20)
        draw.text((x, y + 44), _glyph_safe(str(value), value_font), font=value_font, fill="#1b1710")
    draw.line((55, 585, 1145, 585), fill="#1b1710", width=3)
    clock = load_ui_icon("clock", 16)
    if clock is not None:
        image.paste(clock, (58, 596), clock)
        draw.text((80, 594), _freshness(candidate), font=_font("sans", 17, True), fill="#4a4a4a")
    else:
        draw.text((58, 594), _freshness(candidate), font=_font("sans", 17, True), fill="#4a4a4a")
    draw.text((1145, 594), BRAND, font=_font("sans", 19, True), fill="#b3342a", anchor="ra")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path)
    return output_path


def render_terminal_card(
    candidate: dict[str, Any],
    generated: dict[str, Any],
    output_path: Path,
) -> Path:
    image = Image.new("RGB", (W, H), (2, 7, 4))
    draw = ImageDraw.Draw(image)
    for y in range(0, H, 6):
        draw.line((0, y, W, y), fill=(0, 22, 8), width=1)
    _rounded(draw, (35, 30, 1165, 600), 14, outline="#00ff66", width=3)
    draw.rectangle((35, 30, 1165, 82), fill="#04150a")
    for index, color in enumerate(("#ff5f57", "#febc2e", "#28c840")):
        draw.ellipse((58 + index * 34, 47, 78 + index * 34, 67), fill=color)
    draw.text((175, 45), "~/open-source — zsh", font=_font("mono", 21), fill="#8dffb0")

    name = str(candidate.get("name") or "project")
    quick = str(generated.get("quick_start") or "").splitlines()[0] if generated.get("quick_start") else ""
    command = quick if quick and len(quick) <= 64 else f"$ {name.lower()}"
    if not command.startswith("$"):
        command = "$ " + command
    command = command.replace("—", "-").replace("–", "-")
    draw.text((65, 108), command, font=_fit(draw, command, "mono", 32, 760, True, 20), fill="#00ff66")
    title = "> " + _ascii_safe(name.upper())
    draw.text((62, 160), title, font=_fit(draw, title, "mono", 88, 760, True, 38), fill="#eaffef")

    hook = "// " + _ascii_safe(str(generated.get("hook") or candidate.get("description") or ""))
    y = 278
    _hook_font, _hook_lines = _fit_block(draw, _short_copy(hook, 140), "mono", 27, 760, 3, bold=False, minimum=18)
    for line in _hook_lines:
        draw.text((66, y), line, font=_font("mono", 27), fill="#76f79a")
        y += 36

    rows = [
        ("license", _license(candidate)),
        ("language", candidate.get("language") or "—"),
        ("stars", _fmt(candidate.get("stars") or candidate.get("stargazers_count"))),
        ("forks", _fmt(candidate.get("forks") or candidate.get("forks_count"))),
        ("status", _freshness(candidate)),
    ]
    y = 390
    for key, value in rows:
        draw.text((66, y), f"{key:<12}", font=_font("mono", 24), fill="#59d977")
        draw.text((315, y), str(value), font=_font("mono", 24, True), fill="white")
        y += 32

    _rounded(draw, (875, 170, 1115, 410), 18, outline="#00ff66", width=3)
    draw.text((995, 225), ">_", font=_font("mono", 96, True), fill="#00ff66", anchor="ma")
    draw.text((995, 345), "TERMINAL", font=_font("mono", 20, True), fill="#8dffb0", anchor="ma")
    draw.rectangle((65, 552, 86, 580), fill="#00ff66")
    draw.text((100, 553), BRAND, font=_font("mono", 20), fill="#8dffb0")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path)
    return output_path


def _gradient(first: tuple[int, int, int], second: tuple[int, int, int]) -> Image.Image:
    base = Image.new("RGB", (W, H), first)
    top = Image.new("RGB", (W, H), second)
    mask = Image.linear_gradient("L").resize((W, H)).rotate(90)
    return Image.composite(top, base, mask)


# Owner feedback 04.11.2026: the first card had a truncated headline, a
# three-line standfirst drawn on top of the stat band, three colliding stat
# columns and 15-17 px type that turned to mush in Telegram's 940 px preview.
# These bands are FIXED and never overlap; all type is at least 21 px.
AI_BRIEF_FRAME = (70, 48, 1130, 582)
AI_BRIEF_LEFT = 108
AI_BRIEF_WIDTH = 984
AI_BRIEF_HEAD_TOP = 140
AI_BRIEF_BAND_TOP = 470
AI_BRIEF_BAND_BOTTOM = 568
AI_BRIEF_MIN_FONT = 21


def _font_size(font: object) -> int:
    """The font cache is deliberately untyped; only the pixel size is needed."""
    return int(getattr(font, "size", 30))


def _card_hook_layout(
    draw: ImageDraw.ImageDraw, text: str, allowed_height: int
) -> tuple[object, list[str], int]:
    """Fit the WHOLE hook inside its band; never cut a phrase mid-sentence.

    `_fit_block`'s last resort silently drops trailing words - that produced
    a card ending in "a 1.6T model's weights". Here a layout is accepted
    only if every word is still present and the lines fit vertically.
    """
    clean = " ".join(str(text or "").split())
    if not clean:
        return _font("sans", 26, False), [], 34
    for size in (30, 28, 26, 24, 22):
        font = _font("sans", size, False)
        line_height = int(size * 1.32)
        for max_lines in (1, 2, 3, 4):
            if max_lines * line_height > allowed_height:
                continue
            lines = _wrap(draw, clean, font, AI_BRIEF_WIDTH, max_lines)
            if " ".join(lines) == clean:
                return font, lines, line_height
    # Only an unreasonably long hook gets here: one readable line, clipped at
    # a word boundary with an explicit ellipsis rather than a dangling phrase.
    font = _font("sans", 22, False)
    words = clean.split()
    while words and draw.textlength(" ".join(words) + "…", font=font) > AI_BRIEF_WIDTH:
        words.pop()
    return font, [" ".join(words).rstrip(" ,;:.——") + "…"] if words else [], 29


def ai_brief_card_geometry(
    draw: ImageDraw.ImageDraw,
    headline: str,
    standfirst: str,
) -> dict[str, Any]:
    """Pure vertical geometry: every text block gets its own non-overlapping band."""
    head_font, head_lines = _fit_block(
        draw, headline, "sans", 58, AI_BRIEF_WIDTH, 3, bold=True, minimum=36
    )
    head_lh = int(_font_size(head_font) * 1.18)
    head_bottom = AI_BRIEF_HEAD_TOP + len(head_lines) * head_lh
    stand_top = head_bottom + 22

    allowed = (AI_BRIEF_BAND_TOP - 16) - stand_top
    stand_font, stand_lines, stand_lh = _card_hook_layout(draw, standfirst, allowed)
    stand_bottom = stand_top + len(stand_lines) * stand_lh
    return {
        "head_font": head_font,
        "head_lines": head_lines,
        "head_top": AI_BRIEF_HEAD_TOP,
        "head_lh": head_lh,
        "head_bottom": head_bottom,
        "stand_font": stand_font,
        "stand_lines": stand_lines,
        "stand_top": stand_top,
        "stand_lh": stand_lh,
        "stand_bottom": stand_bottom,
        "band_top": AI_BRIEF_BAND_TOP,
        "band_bottom": AI_BRIEF_BAND_BOTTOM,
    }


def ai_brief_card_columns(models_line: str, stories: int) -> tuple[tuple[int, int, str, str], ...]:
    """Two wide, non-overlapping stat columns (pure, so tests can measure)."""
    # Two short values only: long copy forced the old card down to 15 px.
    short_models = " · ".join((models_line or "").split(" · ")[:2]) or "Frontier model watch"
    short_format = f"{stories} stories · ad-free" if stories else "No ads · no hype"
    return (
        (116, 620, "MODELS IN THIS BRIEF", short_models),
        (772, 320, "FORMAT", short_format),
    )


def render_ai_brief_card(
    headline: str,
    standfirst: str,
    models_line: str,
    output_path: Path,
    *,
    stories: int = 0,
) -> Path:
    image = _gradient((12, 8, 40), (45, 15, 78)).convert("RGBA")
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    for x, y, radius, color in [
        (995, 55, 230, (0, 210, 255, 145)),
        (120, 510, 260, (255, 65, 180, 120)),
        (650, 90, 130, (70, 255, 170, 80)),
    ]:
        glow_draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color)
    image = Image.alpha_composite(image, glow.filter(ImageFilter.GaussianBlur(55)))

    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rounded_rectangle(AI_BRIEF_FRAME, radius=34, fill=(10, 16, 42, 150), outline=(255, 255, 255, 130), width=2)
    _pill(
        od, 108, 82, "AI BRIEF · MODEL WATCH", "#ffffff",
        (255, 255, 255, 38), _font("sans", 22, True),
        outline=(255, 255, 255, 95),
    )
    # Solid band: small white type needs real contrast, not 40% black.
    od.rounded_rectangle(
        (90, AI_BRIEF_BAND_TOP, 1110, AI_BRIEF_BAND_BOTTOM),
        radius=22, fill=(6, 10, 26, 215), outline=(255, 255, 255, 95), width=2,
    )
    image = Image.alpha_composite(image, overlay)
    draw = ImageDraw.Draw(image)
    draw.text((1092, 84), BRAND, font=_font("mono", 22), fill=(220, 235, 255), anchor="ra")

    geo = ai_brief_card_geometry(draw, headline, standfirst)
    y = geo["head_top"]
    for line in geo["head_lines"]:
        draw.text((AI_BRIEF_LEFT, y), line, font=geo["head_font"], fill="white", anchor="lt")
        y += geo["head_lh"]
    y = geo["stand_top"]
    for line in geo["stand_lines"]:
        draw.text((AI_BRIEF_LEFT, y), line, font=geo["stand_font"], fill=(232, 240, 255), anchor="lt")
        y += geo["stand_lh"]

    # Two generous columns instead of three colliding ones. No source
    # attribution anywhere (owner decision 04.11.2026).
    label_font = _font("sans", AI_BRIEF_MIN_FONT, True)
    value_size = 27
    for x, width, label, value in ai_brief_card_columns(models_line, stories):
        draw.text((x, 486), label, font=label_font, fill=(150, 205, 255), anchor="lt")
        value_font = _fit(draw, value, "sans", value_size, width, True, AI_BRIEF_MIN_FONT + 1)
        draw.text((x, 518), value, font=value_font, fill="white", anchor="lt")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.convert("RGB").save(output_path)
    return output_path


def _week_label(records: Iterable[dict[str, Any]]) -> str:
    """The week this digest belongs to, in the card's own voice.

    A forwarded picture with no date is a picture of nothing in particular: the
    reader cannot tell whether it is current. The label comes from the records
    themselves, so it cannot disagree with the post it belongs to.
    """
    stamps = [
        parsed
        for parsed in (
            _parse_day(record.get("published_at")) for record in (records or [])
        )
        if parsed
    ]
    if not stamps:
        return ""
    last = max(stamps)
    start = last - timedelta(days=6)
    # Uppercase month abbreviations without a locale dependency.
    months = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN",
              "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
    if start.month == last.month:
        return f"WEEK OF {start.day:02d}–{last.day:02d} {months[last.month - 1]} {last.year}"
    return (f"WEEK OF {start.day:02d} {months[start.month - 1]}"
            f"–{last.day:02d} {months[last.month - 1]} {last.year}")


def _parse_day(value: Any) -> Any:
    from datetime import date as _date  # local: keeps module import list short

    text = str(value or "")[:10]
    try:
        return _date.fromisoformat(text)
    except ValueError:
        return None


def _card_one_liner(record: dict[str, Any]) -> str:
    """What the project is, in one clipped line, from copy we already wrote."""
    generated = record.get("generated") or {}
    text = str(generated.get("hook") or record.get("description") or "").strip()
    if not text:
        return ""
    text = " ".join(text.split())
    if len(text) > 74:
        cut = text[:74].rsplit(" ", 1)[0]
        text = cut + "…"
    return text


def render_digest_card(records: Iterable[dict[str, Any]], output_path: Path) -> Path:
    image = Image.new("RGB", (W, H), (247, 239, 222))
    draw = ImageDraw.Draw(image)
    draw.text((600, 34), "THE OPEN SOURCE DAILY", font=_font("serif", 30, True), fill="#1b1710", anchor="ma")
    draw.line((55, 82, 1145, 82), fill="#1b1710", width=4)
    draw.line((55, 92, 1145, 92), fill="#b3342a", width=3)
    draw.text((58, 110), "SUNDAY EDITION · WEEK IN REVIEW", font=_font("sans", 18, True), fill="#b3342a")
    draw.text((56, 138), "Top 5 of the Week", font=_font("serif", 72, True), fill="#111111")
    draw.text((1145, 148), _week_label(records), font=_font("sans", 20, True), fill="#1b1710", anchor="ra")
    y = 236
    for index, record in enumerate(list(records)[:5], 1):
        name = str(record.get("name") or record.get("full_name") or "Project")
        meta = " · ".join(part for part in [str(record.get("language") or ""), str(record.get("category") or "")] if part)
        # Owner 08.11: internal traffic counts are nobody's business in the
        # channel (and at this scale they are not a useful signal either).
        # Show the one number a reader can actually compare: GitHub stars.
        try:
            metric = f"{int(record['stars']):,} stars".replace(",", " ")
        except (KeyError, TypeError, ValueError):
            metric = "stars n/a"
        draw.text((62, y), str(index), font=_font("serif", 38, True), fill="#b3342a")
        draw.text((115, y), name, font=_fit(draw, name, "sans", 32, 560, True, 19), fill="#111111")
        # 08.11: star counts are much wider than the old short numbers; keep
        # a clear gutter before the longest meta line ("TypeScript · DevTools").
        draw.text((680, y + 6), meta, font=_font("sans", 19), fill="#5c5c5c")
        draw.text((1135, y + 1), metric, font=_font("serif", 27, True), fill="#111111", anchor="ra")
        # Owner 06.12: the digest is the post readers forward, and a forwarded
        # picture used to show five names and nothing about what they are. One
        # clipped line per pick makes the image answer that on its own.
        one_liner = _card_one_liner(record)
        if one_liner:
            draw.text((115, y + 36), one_liner, font=_font("sans", 19), fill="#4a4a4a")
        y += 72
        draw.line((60, y - 12, 1140, y - 12), fill="#cdbfa6", width=3)
    # Human-readable only: no internal counters, no service labels.
    note = "This week's five picks · GitHub stars shown"
    draw.text((58, 592), note, font=_font("sans", 18), fill="#5c5c5c")
    draw.text((1145, 600), BRAND, font=_font("sans", 18, True), fill="#b3342a", anchor="ra")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path)
    return output_path


def render_project_card(
    candidate: dict[str, Any],
    generated: dict[str, Any],
    output_path: Path,
    *,
    issue_number: int | None = None,
    portrait: bool = False,
) -> tuple[Path, str]:
    """Render the card for a Telegram post.

    Landscape (1200x630) is the owner's choice as of 2026-11-01. The 4:5
    portrait layout stays available behind ``portrait=True`` for feed tests;
    it fills the same phone column with roughly twice the type size, but the
    horizontal card is what the channel uses.
    """
    # A project name with a newline used to break the text layout; the
    # exception was caught and the post silently lost its card. Flatten it.
    candidate = dict(candidate)
    candidate["name"] = " ".join(str(candidate.get("name") or "").split())
    candidate["full_name"] = " ".join(str(candidate.get("full_name") or "").split())
    if _is_terminal(candidate, generated):
        return render_terminal_card(candidate, generated, output_path), "neon_terminal"
    if portrait:
        from .cards_portrait import render_portrait_card

        return render_portrait_card(candidate, generated, output_path, issue_number=issue_number), "editorial_portrait"
    return render_editorial_card(candidate, generated, output_path, issue_number=issue_number), "editorial_daily"


def render_ai_brief_card_v4(
    headline: str,
    standfirst: str,
    models_line: str,
    output_path: Path,
    *,
    stories: int = 0,
    rumours: int = 0,
    subhead: str = "",
    facts_line: str = "",
    date_label: str = "",
) -> Path:
    """Owner-approved card D, made legible after Telegram re-compression.

    Owner 08.11 (second pass): Telegram shows the card as a LINK PREVIEW and
    re-compresses it. The 80px grid caused moire, and 17-19px masthead,
    handle and footer text disappeared. Everything small is now at least
    24px and the grid is gone; the gold/white contrast survives JPEG.
    """
    from datetime import date as _date  # local: keeps the module import light
    from PIL import Image, ImageDraw

    cyan = (110, 226, 255)
    mint = (140, 248, 208)
    gold = (255, 205, 120)
    white = (244, 249, 255)
    dim = (188, 208, 232)          # was (146,168,200): too dim after JPEG
    rule = (52, 78, 118)
    image = Image.new("RGB", (W, H), (8, 12, 22))
    draw = ImageDraw.Draw(image)
    # No 80px grid: it turned into moire once Telegram downscaled the PNG.
    draw.rectangle([0, 0, 12, H], fill=cyan)

    label = " ".join(str(date_label or "").split())
    try:
        label = _date.fromisoformat(label[:10]).strftime("%d %b %Y").upper()
    except ValueError:
        pass
    if not label:
        label = "TELEGRAM SOURCES"

    mono = _font("mono", 24, True)
    mono_s = _font("mono", 23, False)
    draw.text((64, 46), f"AI BRIEF  /  {label}", font=mono, fill=cyan)
    handle = "@GitHub_Open_Source"
    draw.text(
        (W - 64 - draw.textlength(handle, font=mono_s), 48),
        handle, font=mono_s, fill=dim,
    )
    draw.line([(64, 108), (W - 64, 108)], fill=rule, width=2)

    def wrap(text: str, font: Any, max_width: int) -> list[str]:
        out: list[str] = []
        current = ""
        for word in text.split():
            trial = (current + " " + word).strip()
            if draw.textlength(trial, font=font) <= max_width:
                current = trial
            else:
                if current:
                    out.append(current)
                current = word
        if current:
            out.append(current)
        return out

    phrase = " ".join(
        str(standfirst or headline or "A 35-year-old math problem fell on a Tuesday.").split()
    )
    # Fit the WHOLE phrase: no fixed three-line cut and no ellipsis.
    lines: list[str] = []
    big = _font("sans", 62, True)
    line_h = 76
    for size in range(62, 35, -2):
        candidate_font = _font("sans", size, True)
        candidate_lines = wrap(phrase, candidate_font, 1030)
        candidate_h = round(size * 1.23)
        if len(candidate_lines) <= 3 and 158 + len(candidate_lines) * candidate_h <= 418:
            big, lines, line_h = candidate_font, candidate_lines, candidate_h
            break
    else:  # pragma: no cover - only an absurdly long phrase reaches here
        big = _font("sans", 36, True)
        lines = wrap(phrase, big, 1030)[:4]
        line_h = 46

    top = 158
    for index, line in enumerate(lines):
        draw.text(
            (64, top + index * line_h), line, font=big,
            fill=gold if index == len(lines) - 1 else white,
        )
    sub_top = top + len(lines) * line_h + 28
    sub = _font("sans", 30, False)
    sub_text = " ".join(str(subhead or models_line or "").split())
    if not sub_text:
        sub_text = f"{stories or 5} stories worth checking before your next eval run."
    sub_lines = wrap(sub_text, sub, 1000)[:2]
    for index, line in enumerate(sub_lines):
        draw.text((66, sub_top + index * 42), line, font=sub, fill=dim)
    draw.line([(64, 532), (W - 64, 532)], fill=rule, width=2)
    footer = _font("mono", 24, True)
    facts = " ".join(str(facts_line or models_line or "").split())
    if not facts:
        facts = f"{stories or 5} stories  ·  no ads"
    draw.text((64, 556), facts[:80], font=footer, fill=mint)
    right = "no ads · no hype"
    draw.text(
        (W - 64 - draw.textlength(right, font=footer), 556),
        right, font=footer, fill=dim,
    )
    image.save(output_path)
    return output_path



#: Font sizes below this are unreadable after Telegram re-compresses the card
#: (owner 08.11: masthead and footer "disappeared"). Nothing small goes lower.
BRIEF_CARD_MIN_SMALL = 24


def _fit_one_line(draw: Any, text: str, width: int,
                  sizes: tuple[int, ...]) -> tuple[Any, str]:
    """Largest size at which `text` still fits on one line, else the smallest."""
    font = _font("sans", sizes[-1], True)
    for size in sizes:
        candidate = _font("sans", size, True)
        if draw.textlength(text, font=candidate) <= width:
            return candidate, text
    return font, text


def _items_that_fit(draw: Any, text: str, font: Any, width: int) -> str:
    """Drop whole "·" items until the line fits; never cut inside an item.

    Same rule as the news cover (owner 07.12): a half-printed name reads as a
    rendering bug, so a story is either fully named or left out.
    """
    items = [item.strip() for item in " ".join(str(text or "").split()).split("·")
             if item.strip()]
    chosen: list[str] = []
    for item in items:
        candidate = "  ·  ".join([*chosen, item])
        if draw.textlength(candidate, font=font) > width:
            break
        chosen.append(item)
    return "  ·  ".join(chosen)


def inside_items(subhead: str, primary: str, benefit: str) -> str:
    """The names the card prints under "Also inside".

    Two things are dropped, both learned from the live card: the model already
    printed in large type, and any story already named in the benefit line -
    the 06.12 card said "Humanity's First Exam" twice on one screen.
    """
    items = [item.strip() for item in " ".join(str(subhead or "").split()).split("·")
             if item.strip()]
    primary_lower = " ".join(str(primary or "").split()).lower()
    benefit_lower = " ".join(str(benefit or "").split()).lower()

    def already_said(item: str) -> bool:
        # "Qwen4-35B-A3B lands with 3B active parameters" is the same model the
        # card already prints in 96 px and repeats in the benefit line, so the
        # name appearing INSIDE a title counts as a repeat, not just equality.
        lowered = item.lower()
        return (
            lowered in benefit_lower
            or lowered in primary_lower
            or (bool(primary_lower) and primary_lower in lowered)
        )

    kept = [item for item in items if not already_said(item)]
    # An empty line under the benefit was the very defect this function exists
    # to fix, so a repeat still beats a hole.
    return "  ·  ".join(kept or items)


def render_ai_brief_card_v5(
    headline: str,
    standfirst: str,
    models_line: str,
    output_path: Path,
    *,
    stories: int = 0,
    rumours: int = 0,
    subhead: str = "",
    facts_line: str = "",
    date_label: str = "",
) -> Path:
    """Cover card, owner-approved order 07.12: identifier, benefit, contents.

    The v4 card printed a three-line sentence as the biggest element and the
    model name as the smallest, in an empty band - owner's reading was that
    the headlines "come out weak and the design is not great", and the
    hierarchy was half the reason. What a reader scans for is WHICH model;
    the reason to open is WHAT is inside. So the identifier is the largest
    thing on the card, one benefit line sits under it, the other stories
    follow, and the footer counts what is inside instead of claiming
    "no ads · no hype" (that claim cost attention and said nothing).

    Kept from v4 on purpose: the cyan spine, the mono masthead, the three
    colours, the absence of a grid (it moired after Telegram's re-compression)
    and the 24 px floor for small text.
    """
    from datetime import date as _date  # local: keeps the module import light
    from PIL import Image, ImageDraw

    cyan = (110, 226, 255)
    mint = (140, 248, 208)
    gold = (255, 205, 120)
    white = (244, 249, 255)
    dim = (188, 208, 232)
    rule = (52, 78, 118)
    margin = 64
    width = W - 2 * margin

    image = Image.new("RGB", (W, H), (8, 12, 22))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, 12, H], fill=cyan)

    label = " ".join(str(date_label or "").split())
    try:
        label = _date.fromisoformat(label[:10]).strftime("%d %b %Y").upper()
    except ValueError:
        pass
    if not label:
        label = "TELEGRAM SOURCES"

    mono = _font("mono", 24, True)
    mono_s = _font("mono", 23, False)
    draw.text((margin, 46), f"AI BRIEF  /  {label}", font=mono, fill=cyan)
    handle = "@GitHub_Open_Source"
    draw.text((W - margin - draw.textlength(handle, font=mono_s), 48),
              handle, font=mono_s, fill=dim)
    draw.line([(margin, 108), (W - margin, 108)], fill=rule, width=2)

    def wrap(text: str, font: Any, max_width: int, max_lines: int = 2) -> list[str]:
        out: list[str] = []
        current = ""
        for word in str(text or "").split():
            trial = (current + " " + word).strip()
            if draw.textlength(trial, font=font) <= max_width:
                current = trial
                continue
            if current:
                out.append(current)
            current = word
            if len(out) == max_lines:
                return out
        if current and len(out) < max_lines:
            out.append(current)
        return out

    # 1. The identifier: ONE model, as large as it can be. A second name in
    # the same block only makes the pair smaller and harder to scan - the
    # supporting names belong in the "Also inside" line.
    raw_names = " ".join(str(models_line or "").split()).strip(" ·")
    if not raw_names:
        raw_names = " ".join(str(headline or "AI model watch").split())
    parts = [part.strip() for part in raw_names.split("·") if part.strip()]
    names = parts[0] if parts else "AI model watch"
    ident_font = _font("sans", 96, True)
    ident_lines = [names]
    for size, line_h in ((96, 108), (84, 96), (72, 84), (64, 76), (56, 66)):
        font = _font("sans", size, True)
        candidate = wrap(names, font, width, max_lines=2)
        if len(candidate) * line_h <= 226 and all(
            draw.textlength(line, font=font) <= width for line in candidate
        ):
            ident_font, ident_lines = font, candidate
            break
    top = 150
    for index, line in enumerate(ident_lines):
        draw.text((margin - 2, top + index * int(ident_font.size * 1.12)), line,
                  font=ident_font, fill=white)
    cursor = top + len(ident_lines) * int(ident_font.size * 1.12) + 18

    # 2. One benefit line: why a reader should care. Gold, never more than two lines.
    benefit = " ".join(str(standfirst or "").split())
    if benefit:
        for size in (38, 34, 30):
            font = _font("sans", size, False)
            lines = wrap(benefit, font, width, max_lines=2)
            if len(lines) <= 2:
                break
        for index, line in enumerate(lines):
            draw.text((margin, cursor + index * int(size * 1.24)), line,
                      font=font, fill=gold)
        cursor += len(lines) * int(size * 1.24) + 14

    # 3. What else is inside: whole names only, in the brief's own order.
    prefix = "Also inside:  "
    inside_font = _font("sans", 26, False)
    room = width - int(draw.textlength(prefix, font=inside_font))
    others = inside_items(subhead, names, benefit)
    inside = _items_that_fit(draw, others, inside_font, room)
    if inside:
        draw.text((margin, min(cursor + 44, 440)), prefix + inside, font=inside_font, fill=dim)

    # 4. Footer: the measured facts on the left, what is inside on the right.
    draw.line([(margin, 532), (W - margin, 532)], fill=rule, width=2)
    footer = _font("mono", BRIEF_CARD_MIN_SMALL, True)
    # A fact that is already the tail of the benefit line is not a footer fact;
    # the 3697 card printed the same sentence twice, four lines apart.
    benefit_lower = " ".join(str(standfirst or "").split()).lower()
    fact_items = [
        " ".join(item.split()) for item in str(facts_line or "").split("·") if item.strip()
    ]
    kept = [item for item in fact_items if item.lower() not in benefit_lower]
    facts = "  ·  ".join(kept)
    left = _items_that_fit(draw, facts, footer, int(width * 0.62)) if facts else ""
    # 08.12: the first fact missed the narrow column by 15 px and the whole
    # footer fell back to a story counter - the measured numbers vanished
    # silently. A fact may take the full width; the counter gives way to it.
    wide = False
    if facts and not left:
        left = _items_that_fit(draw, facts, footer, int(width * 0.9))
        wide = bool(left)
    if not left:
        left = f"{stories or 5} STORIES INSIDE".upper()
    draw.text((margin, 556), left, font=footer, fill=mint)
    if wide:
        right = ""
    else:
        right = f"{stories} STORIES".upper() if left != f"{stories or 5} STORIES INSIDE".upper() \
            else "EVERY DAY, ONE BRIEF"
    draw.text((W - margin - draw.textlength(right, font=footer), 556),
              right, font=footer, fill=dim)

    image.save(output_path)
    return output_path
