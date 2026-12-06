"""Owner 06.12, item 3: "What you need" is added, nothing is removed.

The article answered "what is it"; people search "how much VRAM", "does it run
on Windows", "what do I install first". The block is additive and factual: it is
printed only when the per-surface call returned lines, and those lines are
instructed to come from the material - never from imagination.
"""
from __future__ import annotations

from ghos_v6.content_adapters import (
    build_devto_body,
    insert_requirements,
    requirements_bullets,
)

BODY = (
    "## What it is\n\nA local inference engine.\n\n"
    "## Key features\n\n- runs offline\n\n"
    "## Getting started\n\n```bash\n./install.sh\n```\n\n"
    "## When not to use it\n\nWithout a GPU.\n"
)
RECORD = {"name": "Strata", "full_name": "o/Strata", "language": "C++", "stars": 100}


def generated(requirements) -> dict:
    surfaces = {"devto_body": BODY}
    if requirements is not None:
        surfaces["devto_requirements"] = requirements
    return {"hook": "h", "summary": "s", "who_for": "devs", "surfaces": surfaces}


def test_the_section_sits_before_the_install_steps():
    body = build_devto_body(RECORD, generated(["8 GB of VRAM", "Python 3.11+"]))
    assert body.index("## What you need") < body.index("## Getting started")
    assert "- 8 GB of VRAM" in body and "- Python 3.11+" in body


def test_without_facts_there_is_no_section_at_all():
    for case in (None, [], ["", "   "]):
        body = build_devto_body(RECORD, generated(case))
        assert "## What you need" not in body, case


def test_the_rest_of_the_article_is_untouched():
    body = build_devto_body(RECORD, generated(["Docker"]))
    for head in ("## What it is", "## Key features", "## Getting started", "## When not to use it"):
        assert head in body
    assert body.count("## Getting started") == 1


def test_republishing_cannot_stack_a_second_section():
    once = insert_requirements(BODY, ["Docker"])
    twice = insert_requirements(once, ["Docker"])
    assert twice.count("## What you need") == 1
    assert twice == once


def test_at_most_four_lines_survive():
    bullets = requirements_bullets(generated([f"Requirement {i}" for i in range(9)]))
    assert len(bullets) == 4


def test_a_line_that_is_not_a_string_list_is_ignored():
    assert requirements_bullets({"surfaces": {"devto_requirements": "Docker"}}) == []
    assert requirements_bullets({}) == []


def test_a_runaway_line_is_dropped_rather_than_printed():
    long_line = "requirement " * 30
    assert requirements_bullets(generated([long_line, "8 GB VRAM"])) == ["8 GB VRAM"]


def test_duplicates_are_printed_once():
    assert requirements_bullets(generated(["Docker", "Docker"])) == ["Docker"]


def test_the_section_also_lands_before_a_body_that_has_no_getting_started():
    body = "## What it is\n\nText.\n\n## Discuss\n\nYour take?\n"
    out = insert_requirements(body, ["8 GB RAM"])
    assert out.index("## What you need") < out.index("## Discuss")
