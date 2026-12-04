"""Owner 04.12: "многие хештеги не популярные, реально никто так не пишет".

Telegram does not publish hashtag volumes, so the closest measurable proxy is
how many repositories carry that topic on GitHub (search ``topic:<tag>``, read
04.12 once and stored in the code). The tag line now:
  * starts from the measured vocabulary, most-searched first;
  * never prints a machine compound from a repository label
    ("compatibility_layer", "directx_12", "agent_readable");
  * keeps the language in the second slot, because that is the most specific
    thing a reader types;
  * uses five slots instead of four - the tag line is free search surface.
"""
from __future__ import annotations

from ghos_v6.content_adapters import hashtags as bluesky_hashtags
from ghos_v6.formatter import _TAG_POPULARITY, _canonical_tag, _hashtags


def test_a_repository_label_is_not_a_tag():
    for label in ("compatibility-layer", "directx-12", "agent-readable", "frame-generation"):
        assert _canonical_tag(label) == "", label


def test_the_popularity_table_is_ordered_sensibly():
    assert _TAG_POPULARITY["python"] > _TAG_POPULARITY["rust"] > _TAG_POPULARITY["zig"]
    assert _TAG_POPULARITY["ai"] > _TAG_POPULARITY["selfhosted"]


def test_the_language_takes_the_second_slot():
    tags = _hashtags({
        "language": "Rust", "category": "AI",
        "topics": ["agent-readable", "ai-agents", "arec"],
        "description": "Record your screen and feed the transcript to Claude Code.",
    })
    assert tags.split()[0] == "#opensource"
    assert tags.split()[1] == "#rust", tags


def test_the_most_searched_words_beat_the_niche_ones():
    tags = _hashtags({
        "language": "TypeScript", "category": "AI",
        "topics": ["mcp", "chrome-devtools", "debugging"],
        "description": "Connect your coding agent to Chrome DevTools.",
    })
    assert "#ai" in tags and "#mcp" in tags, tags
    assert "#debugging" not in tags.split() or tags.split().index("#mcp") < tags.split().index("#debugging")


def test_a_c_plus_plus_project_is_never_tagged_c():
    tags = _hashtags({
        "language": "C++", "category": "Desktop",
        "topics": ["cpp", "c-plus-plus", "image", "viewer"],
        "description": "A fast Windows image viewer",
    })
    assert "#cpp" in tags and "#c" not in tags.split(), tags
    assert "#c_plus_plus" not in tags


def test_the_line_has_five_slots_and_no_dangling_underscores():
    tags = _hashtags({
        "language": "Python", "category": "CLI",
        "topics": ["async", "asyncio", "cross-platform", "download-manager"],
        "description": "Download from HTTP, BitTorrent and FTP in one app.",
    })
    assert 4 <= len(tags.split()) <= 5, tags
    assert "_" not in tags, tags
    # a platform named in the post becomes a searched tag
    assert "#windows" in _hashtags({
        "language": "Rust", "category": "DevTools", "topics": ["image"],
        "description": "A fast Windows image viewer",
    }), "platform tag missing"
    assert all(tag.startswith("#") for tag in tags.split())


def test_a_bare_label_nobody_writes_does_not_fill_a_slot():
    """#arec is the project's own file format, not a search term."""
    tags = _hashtags({
        "language": "Rust", "category": "AI",
        "topics": ["agent-readable", "arec"],
        "description": "Record your screen and feed it to an agent.",
    })
    assert "#arec" not in tags.split(), tags
    assert "#github" in tags.split()


def test_a_word_the_project_uses_in_prose_still_earns_a_slot():
    tags = _hashtags({
        "language": "Rust", "category": "DevTools",
        "topics": ["dearrow", "youtube", "sponsorblock"],
        "description": "An ad-free YouTube client for Windows in a native 25 MB Rust binary.",
    })
    assert "#youtube" in tags.split(), tags


def test_the_generic_devtools_yields_to_a_concrete_field():
    tags = _hashtags({
        "language": "Rust", "category": "DevTools", "topics": [],
        "description": "Run an Xbox Series title natively on Windows with an experimental "
                       "compatibility layer.",
    })
    assert "#gamedev" in tags.split() and "#devtools" not in tags.split(), tags


def test_bluesky_uses_the_same_vocabulary():
    tags = bluesky_hashtags(
        {"language": "TypeScript", "topics": ["compatibility-layer", "mcp"]},
        {"category": "Developer Tools"},
    )
    assert "Compatibility" not in tags, tags
    assert tags.lower().startswith("#opensource"), tags
