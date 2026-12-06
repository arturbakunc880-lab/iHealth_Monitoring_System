"""Blink cycle detection, false-blink filtering and BPM calculation (bug B1)."""

import pytest

from features.blink_counter import BlinkCounter
from utils.config import BlinkConfig

FPS = 30
DT = 1 / FPS


def run(counter, t, seconds, eyes_open=True):
    """Feed constant eye state for `seconds` at 30 fps; returns new time and blinks."""
    blinks = 0
    for _ in range(int(round(seconds * FPS))):
        t += DT
        blinks += counter.update(eyes_open, now=t)
    return t, blinks


def blink(counter, t, closed_secs=0.15):
    t, _ = run(counter, t, closed_secs, eyes_open=False)
    t += DT
    happened = counter.update(True, now=t)
    return t, happened


def test_full_cycle_counts_one_blink():
    c = BlinkCounter()
    t, _ = run(c, 0.0, 1)
    t, happened = blink(c, t)
    assert happened is True
    assert c.total_blinks == 1
    # Duration = first CLOSED frame → first OPEN frame = (closed frames) × DT
    closed_frames = int(round(0.15 * FPS))
    assert c.last_blink_duration == pytest.approx(closed_frames * DT, abs=1e-6)


def test_too_short_closure_is_ignored():
    c = BlinkCounter()
    t, _ = run(c, 0.0, 1)
    c.update(False, now=t + 0.01)
    assert c.update(True, now=t + 0.04) is False      # 30 ms < 70 ms
    assert c.total_blinks == 0


def test_too_long_closure_is_not_a_blink_but_counted_as_long():
    c = BlinkCounter()
    t, _ = run(c, 0.0, 1)
    t, happened = blink(c, t, closed_secs=1.0)
    assert happened is False
    assert c.total_blinks == 0
    assert c.long_closures == 1


def test_bpm_not_reported_before_minimum_observation():
    c = BlinkCounter()
    t, _ = run(c, 0.0, 1)
    t, _ = blink(c, t)
    t, _ = run(c, t, 1.5)
    # S4 reported 40 BPM here; now: not enough data yet.
    assert c.get_bpm_or_none(now=t) is None
    assert c.get_bpm(now=t) == 0.0


def test_bpm_uses_observed_time_not_time_since_oldest_blink():
    c = BlinkCounter()
    t = 0.0
    # 30 s of observation with 6 blinks → 12 BPM
    for _ in range(6):
        t, _ = run(c, t, 4.85)
        t, ok = blink(c, t)
        assert ok
    bpm = c.get_bpm_or_none(now=t)
    observed = c.observed_seconds_in_window(now=t)
    assert observed == pytest.approx(30, abs=0.5)
    assert bpm == pytest.approx(6 / observed * 60, abs=0.2)
    assert 11.5 <= bpm <= 12.5


def test_rolling_window_drops_old_blinks():
    c = BlinkCounter()
    t, _ = run(c, 0.0, 1)
    for _ in range(10):
        t, _ = blink(c, t)
        t, _ = run(c, t, 2)
    assert c.blinks_in_window(now=t) == 10
    t, _ = run(c, t, 61)          # a minute of open eyes, no blinks
    assert c.blinks_in_window(now=t) == 0
    assert c.get_bpm_or_none(now=t) == 0.0
    assert c.total_blinks == 10   # lifetime total is kept


def test_unobserved_time_excluded_from_window():
    c = BlinkCounter()
    t, _ = run(c, 0.0, 20)
    for _ in range(4):
        t, _ = blink(c, t)
    c.mark_unobserved()
    t += 30                       # user away for 30 s – no updates
    t, _ = run(c, t, 5)
    observed = c.observed_seconds_in_window(now=t)
    assert observed < 30          # the 30-s gap is not counted
    assert c.get_bpm_or_none(now=t) == pytest.approx(4 / observed * 60, abs=0.2)


def test_closure_across_unobserved_gap_is_discarded():
    c = BlinkCounter()
    t, _ = run(c, 0.0, 1)
    c.update(False, now=t + DT)
    # face lost for 2 s, then eyes open again – must not become a blink
    assert c.update(True, now=t + 2.0) is False
    assert c.total_blinks == 0


def test_configurable_thresholds():
    cfg = BlinkConfig(min_close_duration=0.2, max_close_duration=0.3)
    c = BlinkCounter(cfg)
    t, _ = run(c, 0.0, 1)
    t, happened = blink(c, t, closed_secs=0.1)
    assert happened is False
    t, happened = blink(c, t, closed_secs=0.23)
    assert happened is True


def test_reset_clears_everything():
    c = BlinkCounter()
    t, _ = run(c, 0.0, 1)
    blink(c, t)
    c.reset()
    assert c.total_blinks == 0 and c.long_closures == 0
    assert c.observed_seconds_in_window(now=t) == 0
