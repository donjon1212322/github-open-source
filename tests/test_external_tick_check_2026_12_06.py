"""The alarm itself needs a smoke test: it fails silently by design.

Cloudflare Cron Triggers do not retry and do not alert, so "the Worker stopped
ticking" and "everything is fine" look identical from the outside until a post
is missing. `tools/external_tick/check.py` compares what the repo says should
happen with what is actually deployed - these tests pin the comparing, not the
network.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "external_tick_check", REPO / "tools" / "external_tick" / "check.py"
)
check_module = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(check_module)

SOURCE = """
const SLOTS = [
  ["00:23", { command: "collect" }],
  ["01:13", { command: "publish", slot: "us_evening" }],   // 20:13 EST
  ["18:53", { command: "poll-close" }, 4],
  ["18:57", { command: "learn" }, 4]
  // a trailing comment without a comma
];
"""

BUILT = """
var SLOTS = [
  ["00:23", { command: "collect" }],
  ["01:13", { command: "publish", slot: "us_evening" }],
  ["18:53", { command: "poll-close" }, 4]
];
function minuteKey(date) {}
"""


def test_the_repo_table_parses_with_its_comments_and_trailing_entry():
    slots = check_module.slots_from_source(SOURCE)
    assert [slot[0] for slot in slots] == ["00:23", "01:13", "18:53", "18:57"]
    assert ("01:13", "publish:us_evening", "") in slots
    assert ("18:57", "learn", "4") in slots


def test_the_minified_deploy_parses_too():
    """esbuild rewrites `const` and strips comments; the table must survive."""
    assert check_module.slots_from_source(BUILT)[-1] == ("18:53", "poll-close", "4")


def test_a_slot_missing_from_the_deploy_is_reported_not_ignored():
    missing, extra = check_module.slot_diff(
        check_module.slots_from_source(SOURCE), check_module.slots_from_source(BUILT)
    )
    assert missing == [("18:57", "learn", "4")]
    assert extra == []


def test_a_slot_the_repo_dropped_is_also_a_finding():
    """Stale slots keep firing after the decision changed - that is a bug too."""
    repo = [("01:13", "publish:us_evening", "")]
    missing, extra = check_module.slot_diff(repo, check_module.slots_from_source(BUILT))
    assert missing == []
    assert ("00:23", "collect", "") in extra


def test_the_shipped_worker_really_has_the_slots_the_tests_claim():
    """Guards against the test above drifting away from the real file."""
    slots = check_module.slots_from_source(
        (REPO / "tools" / "external_tick" / "worker.js").read_text(encoding="utf-8")
    )
    minutes = {slot[0] for slot in slots}
    assert {"00:23", "01:13", "15:13", "18:13", "18:57"} <= minutes
    assert len(slots) >= 20


def test_an_unparsable_file_is_a_problem_not_an_empty_success():
    assert check_module.slots_from_source("no table here") == []
