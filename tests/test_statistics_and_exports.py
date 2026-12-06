"""Statistics queries, CSV export, user settings and new session/worker actions."""

import csv
from datetime import date, datetime, timedelta

import pytest

from core.monitoring_session import MonitoringSession
from database.statistics import (blink_duration_stats, daily_stats, day_start_ts, fmt_duration,
                                 hourly_stats, lifetime_summary, period_summary, recent_activity)
from features.break_reminder import BreakReminder
from features.stats_tracker import SessionStats
from reports.csv_exporter import export_csv, period_bounds
from utils.config import AppConfig
from utils.user_settings import UserSettings

DAY = date(2026, 11, 16)


def _ts(d: date, h: int, m: int = 0) -> float:
    return datetime(d.year, d.month, d.day, h, m).timestamp()


def _add_session(db, start, active, blinks=None, bpm=None, dist=None, done=0, skipped=0,
                 long_closures=0):
    sid = db.create_session(start, "haar")
    db.save_session_progress(sid, SessionStats(
        started_at_wall=start, ended_at_wall=start + active, active_secs=active, away_secs=0,
        break_secs=0, total_blinks=blinks, long_closures=long_closures, avg_bpm=bpm,
        avg_distance_cm=dist, breaks_completed=done, breaks_skipped=skipped))
    return sid


def test_daily_stats_weighted_averages(db):
    _add_session(db, _ts(DAY, 9), 3600, blinks=900, bpm=15.0, dist=60.0, done=2, skipped=1)
    _add_session(db, _ts(DAY, 14), 1200, blinks=200, bpm=10.0, dist=50.0, done=1)
    _add_session(db, _ts(DAY + timedelta(days=1), 10), 600, blinks=100, bpm=12.0, dist=55.0)
    days = daily_stats(db, DAY, 3)
    assert [d.day for d in days] == [DAY, DAY + timedelta(days=1), DAY + timedelta(days=2)]
    d0 = days[0]
    assert d0.sessions == 2 and d0.active_secs == 4800 and d0.blinks == 1100
    assert d0.avg_bpm == pytest.approx((15 * 3600 + 10 * 1200) / 4800, abs=0.051)  # 1-decimal rounding
    assert d0.avg_distance_cm == pytest.approx((60 * 3600 + 50 * 1200) / 4800, abs=0.051)
    assert (d0.breaks_completed, d0.breaks_skipped) == (3, 1)
    assert d0.break_compliance == pytest.approx(0.75)
    assert days[2].sessions == 0 and days[2].blinks is None and days[2].avg_bpm is None


def test_s4_imported_values_excluded_from_blink_statistics(db, tmp_path):
    import json
    from database.json_migration import migrate_legacy_stats
    legacy = tmp_path / "stats.json"
    legacy.write_text(json.dumps([{"start_time": "2026-11-16 08:00:00", "duration_secs": 600,
                                   "avg_bpm": 66.0, "avg_distance_cm": 45, "total_blinks": 300}]))
    migrate_legacy_stats(db, legacy, tmp_path / "b")
    _add_session(db, _ts(DAY, 9), 600, blinks=120, bpm=12.0, dist=55.0)
    agg = period_summary(db, day_start_ts(DAY), day_start_ts(DAY + timedelta(days=1)))
    assert agg.sessions == 2 and agg.active_secs == 1200
    assert agg.avg_bpm == 12.0 and agg.blinks == 120          # S4 66 BPM / 300 ignored
    assert agg.avg_distance_cm == pytest.approx(50.0)          # distance still used


def test_hourly_stats_from_samples_blinks_and_breaks(db):
    sid = _add_session(db, _ts(DAY, 9), 7200)
    samples = [(_ts(DAY, 9) + i, 55.0, 14.0, 1) for i in range(120)]
    samples += [(_ts(DAY, 10) + i, None, None, 0) for i in range(60)]
    blinks = [(_ts(DAY, 9) + i * 5, 150.0) for i in range(10)]
    breaks = [(_ts(DAY, 10, 5), _ts(DAY, 10, 5) + 20, 20.0, "completed"),
              (_ts(DAY, 10, 30), _ts(DAY, 10, 30) + 3, 3.0, "skipped")]
    db.save_session_progress(sid, SessionStats(_ts(DAY, 9), None, 7200, 0, 0, 10, 0, 14.0, 55.0, 1, 1),
                             samples=samples, blinks=blinks, breaks=breaks)
    hours = hourly_stats(db, DAY)
    assert hours[9].active_minutes == 2.0 and hours[9].avg_bpm == 14.0
    assert hours[9].avg_distance_cm == 55.0 and hours[9].blinks == 10
    assert hours[10].active_minutes == 0 and hours[10].avg_bpm is None
    assert (hours[10].breaks_completed, hours[10].breaks_skipped) == (1, 1)


def test_blink_duration_stats(db):
    sid = _add_session(db, _ts(DAY, 9), 600)
    durations = [100, 120, 200, 300, 450, 599]
    db.save_session_progress(sid, SessionStats(_ts(DAY, 9), None, 600, 0, 0, 6, 0, None, None, 0, 0),
                             blinks=[(_ts(DAY, 9) + i, d) for i, d in enumerate(durations)])
    s = blink_duration_stats(db, day_start_ts(DAY), day_start_ts(DAY + timedelta(days=1)))
    assert s.count == 6 and s.avg_ms == pytest.approx(sum(durations) / 6, abs=1)
    assert [n for _label, n in s.bins] == [2, 1, 1, 2]


def test_lifetime_and_recent_activity(db):
    sid = _add_session(db, _ts(DAY, 9), 600, blinks=10, done=1)
    db.save_session_progress(sid, SessionStats(_ts(DAY, 9), None, 600, 0, 0, 10, 0, None, None, 1, 0),
                             breaks=[(_ts(DAY, 9, 5), _ts(DAY, 9, 5) + 20, 20.0, "completed")])
    life = lifetime_summary(db)
    assert life.sessions == 1 and life.live_sessions == 1
    assert life.first_session == datetime.fromtimestamp(_ts(DAY, 9))
    events = recent_activity(db)
    assert [e["kind"] for e in events] == ["break", "session"]


def test_csv_export_files_and_contents(db, tmp_path):
    sid = _add_session(db, _ts(DAY, 9), 1800, blinks=300, bpm=10.0, dist=58.0, done=1)
    db.save_session_progress(sid, SessionStats(_ts(DAY, 9), None, 1800, 0, 0, 300, 0, 10.0, 58.0, 1, 0),
                             samples=[(_ts(DAY, 9) + 1, 58.0, 10.0, 1)],
                             blinks=[(_ts(DAY, 9) + 2, 140.0)],
                             breaks=[(_ts(DAY, 9, 20), _ts(DAY, 9, 20) + 20, 20.0, "completed")])
    res = export_csv(db, day_start_ts(DAY), day_start_ts(DAY + timedelta(days=1)), tmp_path, "today")
    names = sorted(p.name for p in res.files)
    assert names == ["blinks.csv", "breaks.csv", "daily_summary.csv", "measurements.csv", "sessions.csv"]
    with open(res.folder / "sessions.csv", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    assert rows[0]["total_blinks"] == "300" and rows[0]["screen_time_min"] == "30.0"
    with open(res.folder / "daily_summary.csv", encoding="utf-8-sig") as fh:
        daily = list(csv.DictReader(fh))
    assert daily[0]["date"] == DAY.isoformat() and daily[0]["breaks_completed"] == "1"
    assert res.rows["blinks.csv"] == 1 and res.rows["breaks.csv"] == 1


def test_period_bounds():
    today = date(2026, 11, 18)
    s, e, label = period_bounds("week", today)
    assert datetime.fromtimestamp(s).date() == date(2026, 11, 12)
    assert datetime.fromtimestamp(e).date() == date(2026, 11, 19) and label == "week"
    assert period_bounds("all", today)[0] == 0.0


def test_user_settings_roundtrip_clamp_and_apply(db):
    s = UserSettings(display_name="Artur Bakunts", too_close_cm=5, work_interval_min=30,
                     min_close_ms=900, max_close_ms=300, theme="neon")
    s.clamp()
    assert s.too_close_cm == 25 and s.theme == "dark"
    # limits (30–200 ms / 250–1500 ms) guarantee min < max after clamping
    assert (s.min_close_ms, s.max_close_ms) == (200, 300)
    assert s.save(db) is None
    loaded = UserSettings.load(db)
    assert loaded.display_name == "Artur Bakunts" and loaded.initials == "AB"
    cfg = AppConfig()
    loaded.apply_to(cfg)
    assert cfg.breaks.work_interval_seconds == 1800 and cfg.distance.too_close_cm == 25


def test_live_threshold_change_affects_running_blink_counter():
    cfg = AppConfig()
    s = MonitoringSession(None, cfg)
    assert s.blinks.MIN_CLOSE_DURATION == pytest.approx(0.07)
    UserSettings(min_close_ms=120).apply_to(cfg)
    assert s.blinks.MIN_CLOSE_DURATION == pytest.approx(0.12)


def test_start_break_now(clock):
    r = BreakReminder(now=0.0)
    ev = r.start_break_now(now=10.0)
    assert ev.kind == "started" and r.should_show_break()
    assert r.start_break_now(now=11.0) is None


def test_session_break_now_and_reset_calibration(db, clock):
    s = MonitoringSession(db, AppConfig(), mono_clock=clock.mono, wall_clock=clock.wall)
    s.start("test")
    assert s.start_break_now() is True and s.snapshot().break_active
    clock.advance(1)
    assert s.skip_break() is True and s.snapshot().breaks_skipped == 1
    db.set_setting("distance_calibration", {"reference_distance_cm": 50, "reference_width_px": 240,
                                            "reference_frame_width_px": 640})
    s.reset_calibration()
    assert db.get_setting("distance_calibration") is None
    assert not s.distance.calibration.calibrated


def test_delete_history_keeps_current(db):
    a = _add_session(db, _ts(DAY, 9), 600)
    b = _add_session(db, _ts(DAY, 10), 600)
    assert db.delete_history(keep_session_id=b) == 1
    assert [r["id"] for r in db.list_sessions()] == [b] and a != b


def test_fmt_duration():
    assert fmt_duration(45) == "45s" and fmt_duration(720) == "12m" and fmt_duration(3900) == "1h 05m"


def test_query_rejects_writes(db):
    with pytest.raises(ValueError):
        db.query("DELETE FROM sessions")
