"""Presence detection and statistics aggregation (bugs B2, B3, B5, B7)."""

import pytest

from features.presence_tracker import PresenceTracker
from features.stats_tracker import StatsTracker, format_hms


def test_presence_grace_period():
    p = PresenceTracker()
    assert p.update(False, now=0) is False           # never seen yet
    assert p.update(True, now=1) is True
    assert p.update(False, now=5.9) is True          # within 5 s
    assert p.update(False, now=6.5) is False


def test_time_split_into_active_away_break():
    s = StatsTracker()
    s.start_session(wall_now=0, mono_now=0)
    s.advance_time("active", 10)
    s.advance_time("away", 15)
    s.advance_time("break", 35)
    s.advance_time("active", 40)
    assert (s.active_secs, s.away_secs, s.break_secs) == (15, 5, 20)
    assert s.session_duration_seconds() == 40
    assert s.format_screen_time() == "00:00:15"


def test_whole_session_averages_not_last_10_seconds():
    s = StatsTracker()
    s.start_session(wall_now=0, mono_now=0)
    for _ in range(60):
        s.record_bpm(20.0)
    for _ in range(10):
        s.record_bpm(5.0)
    # S4 returned 5.0 here (B5); true mean is 17.86
    assert s.avg_bpm() == pytest.approx(17.9, abs=0.05)


def test_none_and_invalid_samples_ignored():
    s = StatsTracker()
    s.start_session(wall_now=0, mono_now=0)
    s.record_bpm(None)
    s.record_distance(None)
    s.record_distance(0)
    assert s.avg_bpm() == 0.0 and s.avg_distance() == 0.0
    snap = s.snapshot()
    assert snap.avg_bpm is None and snap.avg_distance_cm is None


def test_breaks_and_blinks_recorded():
    s = StatsTracker()
    s.start_session(wall_now=0, mono_now=0)
    s.record_break("completed")
    s.record_break("completed")
    s.record_break("skipped")
    s.set_blink_totals(42, 3)
    snap = s.snapshot()
    assert (snap.breaks_completed, snap.breaks_skipped) == (2, 1)
    assert snap.total_blinks == 42 and snap.long_closures == 3
    assert s.breaks_taken == 2
    with pytest.raises(ValueError):
        s.record_break("maybe")


def test_end_session_is_idempotent():
    s = StatsTracker()
    s.start_session(wall_now=100, mono_now=0)
    s.end_session(wall_now=150, mono_now=50)
    s.end_session(wall_now=999, mono_now=900)
    assert s.snapshot().ended_at_wall == 150


def test_format_hms():
    assert format_hms(3725.9) == "01:02:05"
    assert format_hms(-3) == "00:00:00"
