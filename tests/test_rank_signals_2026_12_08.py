"""The scoring model promised three things the code did not always do."""
from __future__ import annotations

import datetime

from ghos_v6.rank import score_components, star_signals

NOW = datetime.datetime(2026, 12, 8, 3, 0, tzinfo=datetime.timezone.utc)


def _candidate(**kw):
    base = {
        "full_name": "x/y", "stars": 4000, "forks": 180,
        "created_at": "2026-11-20T00:00:00Z", "pushed_at": "2026-12-07T00:00:00Z",
        "license": {"spdx_id": "MIT"}, "topics": ["a"] * 6, "readme_len": 5000,
        "star_history": [["2026-12-01", 2000, 100], ["2026-12-05", 3500, 160],
                         ["2026-12-07", 4000, 180]],
    }
    base.update(kw)
    return base


def test_three_snapshots_are_enough_for_acceleration():
    """The docstring promised three points over four days; a calendar midpoint
    split left one half empty and the signal vanished."""
    rising = _candidate(star_history=[["2026-12-01", 1000, 90], ["2026-12-05", 1200, 120],
                                      ["2026-12-07", 3000, 180]])
    signals = star_signals(rising, now=NOW)
    assert signals["acceleration_known"], signals
    assert signals["acceleration"] > 1.0, signals


def test_two_snapshots_are_not_enough_and_say_so():
    signals = star_signals(_candidate(star_history=[["2026-12-05", 3000, 100]]), now=NOW)
    assert not signals["acceleration_known"]


def test_an_unmeasurable_signal_is_neutral_not_zero():
    """A single lookup must not cost 12 points for our own missing history."""
    with_history = score_components(_candidate(), now=NOW)
    without = score_components(_candidate(star_history=[]), now=NOW)
    assert without["acceleration"] == 0.5, without["acceleration"]
    assert with_history["acceleration"] >= 0.0


def test_growth_still_beats_absolute_popularity():
    """Owner's rule 23.11: a star count is not interest."""
    fast = score_components(_candidate(), now=NOW)
    famous_stagnant = score_components(
        _candidate(stars=15000, created_at="2024-01-01T00:00:00Z", forks=300,
                   star_history=[["2026-11-01", 14900, 300], ["2026-12-07", 15000, 302]]),
        now=NOW,
    )
    assert fast["growth"] > famous_stagnant["growth"]
    assert famous_stagnant["popularity"] > fast["popularity"]


def test_a_farm_owner_and_a_missing_licence_lose_reliability():
    clean = score_components(_candidate(), now=NOW)
    farm = score_components(_candidate(owner_repo_count=10), now=NOW)
    no_licence = score_components(_candidate(license={}), now=NOW)
    assert clean["reliability"] == 1.0
    assert farm["reliability"] < clean["reliability"]
    assert no_licence["reliability"] < clean["reliability"]
