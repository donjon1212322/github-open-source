"""The three mutation anchors from 24.11-03.12 that survived a green suite.

Found on 04.12 while adding the external-stats anchors: the suite was green
while three owner decisions had no test that could fail. Each test below pins
the intent of exactly one anchor.
"""
from __future__ import annotations

from ghos_v6.formatter import _canonical_tag, _hashtags


def test_a_synonym_topic_still_becomes_the_word_people_type():
    """03.12: "#opensource #cpp #desktop #c_plus_plus" said cpp twice.

    Dropping the duplicate is not enough - the synonym must *become* #cpp,
    otherwise a repository labelled ``c_plus_plus`` loses its language.
    """
    assert _canonical_tag("c_plus_plus") == "cpp"
    assert _canonical_tag("c_sharp") == "csharp"
    assert _canonical_tag("dev_tools") == "devtools"
    tags = _hashtags({"topics": ["c_plus_plus"], "description": "A tiny build cache."})
    assert "#cpp" in tags.split(), tags


def test_a_console_port_is_not_published_as_a_developer_tool():
    """28.11: a game port reached the channel tagged #devtools."""
    tags = _hashtags({
        "language": "Rust",
        "category": "Developer Tools",
        "topics": ["developer-tools", "xbox", "recompilation"],
        "description": "Run classic console games natively on PC.",
    })
    assert "#devtools" not in tags.split(), tags
    # The project's own field wins the free slot instead: #gamedev is the
    # measured tag for "console games", and it is what a reader searches.
    assert "#gamedev" in tags.split(), tags


def test_a_topic_starting_with_a_digit_is_not_a_dead_hashtag():
    """24.11: Telegram hashtags cannot start with a digit, so #3ds was dead."""
    assert _canonical_tag("3ds") == ""
    assert _canonical_tag("2fa") == ""
    tags = _hashtags({"topics": ["3ds", "emulator"], "description": "An emulator."})
    assert all(not part[1:2].isdigit() for part in tags.split()), tags
