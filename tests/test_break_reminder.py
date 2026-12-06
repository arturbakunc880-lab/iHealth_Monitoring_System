"""20-20-20 break timing, completion/skip events and presence handling."""

from features.break_reminder import BreakReminder, ReminderState
from utils.config import BreakConfig


def step(r, t, seconds, dt=1.0):
    events = []
    end = t + seconds
    while t < end - 1e-9:
        t += dt
        ev = r.tick(now=t)
        if ev:
            events.append(ev)
    return t, events


def test_break_starts_after_20_minutes_of_work():
    r = BreakReminder(now=0.0)
    t, ev = step(r, 0.0, 20 * 60 - 1)
    assert ev == [] and not r.should_show_break()
    assert r.time_until_next_break(now=t) == 1
    t, ev = step(r, t, 1)
    assert [e.kind for e in ev] == ["started"]
    assert r.should_show_break() and r.is_paused()


def test_break_completes_after_20_seconds_and_resumes():
    r = BreakReminder(BreakConfig(work_interval_seconds=60), now=0.0)
    t, _ = step(r, 0.0, 60)
    assert r.get_state() == ReminderState.REMINDING
    assert r.break_countdown_remaining(now=t) == 20
    assert r.break_countdown_remaining(now=t + 0.5) == 20   # rounds up (S4 showed 19)
    t, ev = step(r, t, 20)
    assert [e.kind for e in ev] == ["completed"]
    assert ev[0].duration == 20
    assert r.get_state() == ReminderState.WORKING
    assert r.time_until_next_break(now=t) == 60


def test_skip_records_skipped_event():
    r = BreakReminder(BreakConfig(work_interval_seconds=60), now=0.0)
    t, _ = step(r, 0.0, 60)
    t += 5
    ev = r.skip_break(now=t)
    assert ev.kind == "skipped" and ev.duration == 5
    assert not r.should_show_break()
    assert r.skip_break(now=t) is None             # nothing to skip now


def test_work_timer_pauses_while_user_away():
    r = BreakReminder(BreakConfig(work_interval_seconds=100), now=0.0)
    t, _ = step(r, 0.0, 50)
    r.set_user_present(False, now=t)
    t, ev = step(r, t, 120)                         # away 2 min (< natural reset)
    assert ev == []
    assert r.total_work_elapsed(now=t) == 50
    r.set_user_present(True, now=t)
    t, ev = step(r, t, 50)
    assert [e.kind for e in ev] == ["started"]


def test_long_absence_resets_work_timer():
    r = BreakReminder(BreakConfig(work_interval_seconds=100, natural_break_reset_seconds=300), now=0.0)
    t, _ = step(r, 0.0, 90)
    r.set_user_present(False, now=t)
    t, _ = step(r, t, 300)
    assert r.total_work_elapsed(now=t) == 0
    assert r.natural_resets == 1
    r.set_user_present(True, now=t)
    t, ev = step(r, t, 99)
    assert ev == []


def test_reset_restarts_timer():
    r = BreakReminder(now=0.0)
    step(r, 0.0, 600)
    r.reset(now=600)
    assert r.time_until_next_break(now=600) == 20 * 60
