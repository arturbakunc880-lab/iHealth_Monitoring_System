"""
End-to-end business logic: DetectionResult stream → statistics → database.
Uses hand-made detection results and a fake clock (no webcam needed).
"""

import pytest

from core.monitoring_session import CALIBRATION_SETTING, MonitoringSession
from detection.base import DetectionResult
from utils.config import AppConfig, BreakConfig

FPS = 30
DT = 1 / FPS
FACE_60CM = (200, 100, 200, 200)        # width 200 px on a 640 frame → 60 cm (S4 default)


def det(eyes_open=True, face=FACE_60CM):
    if face is None:
        return DetectionResult(640, 480, detector_name="test")
    return DetectionResult(640, 480, face_box=face, eye_boxes=((0, 0, 1, 1),) if eyes_open else (),
                           eyes_open=eyes_open, detector_name="test")


def feed(session, clock, seconds, **kw):
    snap = None
    for _ in range(int(round(seconds * FPS))):
        clock.advance(DT)
        snap = session.process(det(**kw))
    return snap


def do_blink(session, clock):
    feed(session, clock, 0.15, eyes_open=False)
    clock.advance(DT)
    session.process(det(True))


@pytest.fixture
def session(db, clock):
    s = MonitoringSession(db, AppConfig(), mono_clock=clock.mono, wall_clock=clock.wall)
    s.start("test")
    return s


def test_blinks_and_distance_measured_simultaneously(session, clock):
    feed(session, clock, 2)
    for _ in range(5):
        do_blink(session, clock)
        feed(session, clock, 3)
    snap = session.snapshot()
    assert snap.total_blinks == 5
    assert snap.distance_cm == pytest.approx(60, abs=0.5)        # both at once (B6)
    assert snap.bpm is not None and 14 < snap.bpm < 20


def test_away_time_not_counted_as_screen_time(session, clock):
    feed(session, clock, 10)
    feed(session, clock, 30, face=None)                          # user leaves
    snap = session.snapshot()
    # 5-s grace period counts as active; the rest is away
    assert snap.active_secs == pytest.approx(15, abs=0.2)
    assert snap.away_secs == pytest.approx(25, abs=0.2)
    assert snap.present is False and snap.distance_cm is None and snap.bpm is None


def test_break_completed_and_skipped_are_recorded_and_saved(db, clock):
    cfg = AppConfig(breaks=BreakConfig(work_interval_seconds=10, break_duration_seconds=5))
    s = MonitoringSession(db, cfg, mono_clock=clock.mono, wall_clock=clock.wall)
    s.start("test")
    feed(s, clock, 10.2)
    assert s.snapshot().break_active
    blinks_before = s.snapshot().total_blinks
    do_blink(s, clock)                                           # paused during break
    assert s.snapshot().total_blinks == blinks_before
    feed(s, clock, 5)
    snap = s.snapshot()
    assert not snap.break_active and snap.breaks_completed == 1
    assert snap.break_secs == pytest.approx(5, abs=0.2)

    feed(s, clock, 10.2)
    assert s.snapshot().break_active
    clock.advance(2)
    assert s.skip_break() is True
    assert s.snapshot().breaks_skipped == 1

    s.end()
    row = db.list_sessions()[0]
    assert row["breaks_taken"] == 1 and row["breaks_skipped"] == 1
    assert [b["outcome"] for b in db.list_breaks(row["id"])] == ["completed", "skipped"]


def test_statistics_persisted_with_real_blink_total(db, session, clock):
    feed(session, clock, 2)
    for _ in range(7):
        do_blink(session, clock)
        feed(session, clock, 2)
    session.end()
    session.end()                                                # idempotent (B11)
    row = db.list_sessions()[0]
    assert row["total_blinks"] == 7                              # B2 fixed
    assert row["avg_distance_cm"] == pytest.approx(60, abs=0.5)
    assert db.count_rows("blinks", row["id"]) == 7
    assert db.count_rows("samples", row["id"]) >= 15


def test_periodic_autosave(db, session, clock):
    feed(session, clock, 11)                                     # > 10 s save interval
    assert db.list_sessions()[0]["active_secs"] > 9


def test_no_detector_or_camera_counts_as_away(session, clock):
    for _ in range(20):
        clock.advance(0.25)
        session.process(None)
    snap = session.snapshot()
    assert snap.active_secs == 0 and snap.away_secs == pytest.approx(5, abs=0.01)


def test_calibration_saved_and_reloaded(db, clock):
    s = MonitoringSession(db, AppConfig(), mono_clock=clock.mono, wall_clock=clock.wall)
    s.start("test")
    s.start_calibration(50)
    feed(s, clock, 2, face=(200, 100, 240, 240))
    assert s.snapshot().calibration_state == "done"
    assert db.get_setting(CALIBRATION_SETTING)["reference_distance_cm"] == 50
    s.end()

    s2 = MonitoringSession(db, AppConfig(), mono_clock=clock.mono, wall_clock=clock.wall)
    assert s2.distance.calibration.calibrated
    s2.start("test")
    snap = feed(s2, clock, 1, face=(200, 100, 240, 240))
    assert snap.distance_cm == pytest.approx(50, abs=0.5)


def test_works_without_database(clock):
    s = MonitoringSession(None, mono_clock=clock.mono, wall_clock=clock.wall)
    s.start("test")
    feed(s, clock, 1)
    s.end()
    assert s.snapshot().active_secs > 0
