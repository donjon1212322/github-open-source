"""Every mutation anchor must still exist in the file it targets.

08.12: a code edit moved the text three anchors were looking for. The mutation
gate reported them as SKIP and failed 27 minutes into CI, after the Ruff, Mypy
and Tests steps had already gone green. This test runs with the fast suite and
turns a stale anchor into a 14-second failure with the exact reason named.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import mutation_check  # noqa: E402


def test_every_anchor_still_matches_its_file():
    missing = []
    for path, original, mutated, why in mutation_check.MUTATIONS:
        text = (REPO / path).read_text(encoding="utf-8")
        if original not in text:
            missing.append((path, why))
        if original == mutated:
            missing.append((path, f"{why} (mutation is a no-op)"))
    assert missing == [], (
        "stale mutation anchors - update tools/mutation_check.py to match the "
        f"current code: {missing}"
    )
