"""
Phase 3 integration tests (no webcam):

* eye geometry (EAR, side assignment, quality rules),
* detector factory fallback and runtime recovery,
* MonitoringSession with landmark detections (counting, BPM observation,
  calibration persistence per profile, demo sessions never saved),
* video file source and clip recorder,
* MediaPipe detector on real frames (only if a test video is available:
  set IHEALTH_TEST_VIDEO to a face video).
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from core.monitoring_session import MonitoringSession
from database.database_manager import DatabaseManager
from detection import detector_factory
from detection.base import DetectionResult, DetectorUnavailable, EyeObservation
from detection.eye_metrics import (EYE_A, assess_quality, assign_sides,
                                   eye_aspect_ratio, head_pose_from_matrix)
from utils.config import AppConfig
from utils.video_source import ClipRecorder, VideoFileSource

FPS = 30.0


# ─────────────────────────────────────────────────────────────────────────
# Geometry
# ─────────────────────────────────────────────────────────────────────────

def _eye_points(open_px: float, width: float = 40.0) -> np.ndarray:
    pts = np.zeros((478, 2))
    c1, c2 = EYE_A["corners"]
    pts[c1] = (100, 100)
    pts[c2] = (100 + width, 100)
    for k, (up, lo) in enumerate(EYE_A["pairs"]):
        x = 100 + width * (k + 1) / 4
        pts[up] = (x, 100 - open_px / 2)
        pts[lo] = (x, 100 + open_px / 2)
    return pts


def test_ear_matches_definition():
    assert eye_aspect_ratio(_eye_points(12.0), EYE_A) == pytest.approx(12 / 40)
    assert eye_aspect_ratio(_eye_points(1.0), EYE_A) == pytest.approx(1 / 40)


def test_ear_degenerate_eye_is_none():
    assert eye_aspect_ratio(np.zeros((478, 2)), EYE_A) is None


def test_side_assignment_respects_mirroring():
    assert assign_sides(100, 200, mirrored=True) == ("left", "right")
    assert assign_sides(100, 200, mirrored=False) == ("right", "left")


def test_head_pose_identity_and_yaw():
    assert head_pose_from_matrix(np.eye(4)) == pytest.approx((0.0, 0.0, 0.0))
    a = np.radians(30)
    m = np.eye(4)
    m[:3, :3] = [[np.cos(a), 0, np.sin(a)], [0, 1, 0], [-np.sin(a), 0, np.cos(a)]]
    yaw, pitch, roll = head_pose_from_matrix(m * 2)          # scale must not matter
    assert abs(yaw) == pytest.approx(30, abs=0.01) and abs(pitch) < 0.01


def _q(**kw):
    base = dict(face_width_px=200, eye_a_width=40, eye_b_width=40, eye_a_contour=[(200, 200)],
                eye_b_contour=[(300, 200)], frame_w=640, frame_h=480, yaw=0, pitch=0, roll=0,
                brightness=130, contrast=40, jitter=0.01)
    base.update(kw)
    return assess_quality(**base)


def test_quality_good_conditions():
    q = _q()
    assert q.score == 1.0 and q.issues == () and q.eye_a_ok and q.eye_b_ok


@pytest.mark.parametrize("kw,issue", [
    (dict(brightness=10), "Too dark"),
    (dict(yaw=50), "Head turned"),
    (dict(pitch=45), "Head tilted"),
    (dict(jitter=0.3), "Fast movement"),
])
def test_quality_bad_conditions_make_eyes_unreliable(kw, issue):
    q = _q(**kw)
    assert not q.eye_a_ok and not q.eye_b_ok
    assert any(i.startswith(issue) for i in q.issues)
    assert q.score < 0.45


def test_quality_dim_light_warns_but_keeps_measuring():
    q = _q(brightness=35)
    assert q.eye_a_ok and q.eye_b_ok and q.score >= 0.45
    assert any("Dim" in i for i in q.issues)


def test_quality_one_eye_turned_away():
    q = _q(eye_a_width=15, eye_b_width=40)
    assert not q.eye_a_ok and q.eye_b_ok


def test_quality_eye_at_frame_edge():
    q = _q(eye_b_contour=[(638, 200)])
    assert q.eye_a_ok and not q.eye_b_ok


# ─────────────────────────────────────────────────────────────────────────
# Detector factory / fallback
# ─────────────────────────────────────────────────────────────────────────

def test_factory_falls_back_to_haar_when_model_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("IHEALTH_FACE_MODEL", str(tmp_path / "missing.task"))
    choice = detector_factory.create_detector()
    assert choice.name == "haar"
    assert choice.detector is not None
    assert "model not found" in choice.notice


def test_damaged_model_is_rejected(monkeypatch, tmp_path):
    bad = tmp_path / "face_landmarker.task"
    bad.write_bytes(b"not a model")
    monkeypatch.setenv("IHEALTH_FACE_MODEL", str(bad))
    choice = detector_factory.create_detector()
    assert choice.name == "haar" and "damaged" in choice.notice


class _Failing:
    name = "mediapipe"

    def __init__(self):
        self.restarts = 0

    def detect(self, frame):
        raise RuntimeError("boom")

    def restart(self):
        self.restarts += 1


class _Ok:
    name = "haar"

    def detect(self, frame):
        return DetectionResult(frame.shape[1], frame.shape[0], detector_name="haar")


def test_resilient_detector_restarts_then_falls_back():
    prim = _Failing()
    rd = detector_factory.ResilientDetector(prim, _Ok)
    frame = np.zeros((48, 64, 3), np.uint8)
    for _ in range(2):
        assert rd.detect(frame).face_box is None
    assert prim.restarts == 2 and rd.name == "mediapipe"
    rd.detect(frame)                      # third error → fallback
    assert rd.name == "haar"
    assert "basic detection" in rd.notice
    assert rd.detect(frame).detector_name == "haar"


# ─────────────────────────────────────────────────────────────────────────
# MonitoringSession with landmark detections
# ─────────────────────────────────────────────────────────────────────────

def lm(ear_l, ear_r=None, quality=1.0, face=True):
    if not face:
        return DetectionResult(640, 480, detector_name="mediapipe")
    ear_r = ear_l if ear_r is None else ear_r
    return DetectionResult(640, 480, face_box=(220, 140, 200, 200), detector_name="mediapipe",
                           left_eye=EyeObservation("left", ear_l, True),
                           right_eye=EyeObservation("right", ear_r, True), quality=quality)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def mono(self):
        return self.t

    def wall(self):
        return 1.7e9 + self.t


def drive(session, clock, ears, quality=1.0):
    for e in ears:
        session.process(lm(e, quality=quality) if e is not None else lm(0, face=False))
        clock.t += 1 / FPS


BLINK = [0.22, 0.12, 0.04, 0.03, 0.03, 0.12, 0.24, 0.30]


def make_session(db=None, demo=False, profile_id=None):
    clock = Clock()
    s = MonitoringSession(db, AppConfig(), mono_clock=clock.mono, wall_clock=clock.wall,
                          profile_id=profile_id, demo=demo)
    s.start("mediapipe")
    return s, clock


def test_session_counts_landmark_blinks_and_exposes_eye_fields():
    s, clock = make_session()
    drive(s, clock, [0.30] * 90)                 # learning
    snap = s.snapshot()
    assert snap.landmark_mode and snap.tracking_status == "tracking"
    for _ in range(5):
        drive(s, clock, BLINK + [0.30] * 25)
    snap = s.snapshot()
    assert snap.total_blinks == 5
    assert snap.left_eye_state == "open" and snap.left_ear == pytest.approx(0.30)
    assert 150 <= snap.last_blink_ms <= 400
    assert snap.detection_quality == 1.0


def test_session_never_counts_low_quality_blinks():
    s, clock = make_session()
    drive(s, clock, [0.30] * 90)
    for _ in range(4):
        drive(s, clock, BLINK + [0.30] * 25, quality=0.2)
    snap = s.snapshot()
    assert snap.total_blinks == 0
    assert snap.tracking_status == "unreliable"


def test_session_bpm_excludes_unreliable_time():
    s, clock = make_session()
    drive(s, clock, [0.30] * 90)
    drive(s, clock, [0.30] * int(10 * FPS), quality=0.2)      # 10 s unreliable
    observed = s.snapshot().bpm_observed_secs
    assert observed < 4.0


def test_calibration_is_saved_per_profile_and_reloaded(tmp_path):
    db = DatabaseManager(tmp_path / "t.db")
    s, clock = make_session(db, profile_id=None)
    s.start_blink_calibration()
    drive(s, clock, [0.27] * int(4.3 * FPS))
    for _ in range(3):
        drive(s, clock, BLINK[:-1] + [0.27] * 25)
    snap = s.snapshot()
    assert snap.blink_cal_phase == "done", snap.blink_cal_message
    assert snap.blink_calibrated
    assert snap.total_blinks == 0                # calibration blinks are not counted
    s.end()
    s2, _ = make_session(db)
    assert s2.blink_calibration is not None
    assert s2.blink_calibration.left.baseline == pytest.approx(0.27, abs=0.01)
    s2.reset_blink_calibration()
    s3, _ = make_session(db)
    assert s3.blink_calibration is None
    db.close()


def test_demo_session_never_writes_to_database(tmp_path):
    db = DatabaseManager(tmp_path / "t.db")
    before = len(db.list_sessions())
    s, clock = make_session(None, demo=True)
    drive(s, clock, [0.30] * 90 + BLINK + [0.30] * 30)
    s.flush()
    s.end()
    assert s.snapshot().demo is True
    assert len(db.list_sessions()) == before
    db.close()


def test_haar_detections_still_use_the_phase2_logic():
    s, clock = make_session()
    for open_ in [True] * 10 + [False] * 4 + [True] * 10:
        s.process(DetectionResult(640, 480, face_box=(200, 100, 200, 200), eye_boxes=((250, 150, 30, 20),),
                                  eyes_open=open_, detector_name="haar"))
        clock.t += 1 / FPS
    snap = s.snapshot()
    assert snap.total_blinks == 1 and not snap.landmark_mode
    assert snap.tracking_status == "basic"


# ─────────────────────────────────────────────────────────────────────────
# Video source / recorder
# ─────────────────────────────────────────────────────────────────────────

def _write_video(path: Path, frames: int = 12, fps: float = 30.0):
    rec = ClipRecorder(path, seconds=100, fps=fps, size=(64, 48))
    for i in range(frames):
        img = np.full((48, 64, 3), i * 10, np.uint8)
        rec.write(img, i / fps)
    rec.close()


def test_recorder_and_video_source_roundtrip_and_loop(tmp_path):
    path = tmp_path / "clip.mp4"
    _write_video(path)
    src = VideoFileSource(path)
    assert src.open() and src.is_open
    frames = [src.read() for _ in range(30)]          # longer than the clip → loops
    assert all(f is not None for f in frames)
    assert src.loops >= 1
    src.release()
    assert not src.is_open


def test_video_source_missing_file(tmp_path):
    src = VideoFileSource(tmp_path / "nope.mp4")
    assert src.open() is False
    assert "not found" in src.message


def test_recorder_stops_after_duration(tmp_path):
    rec = ClipRecorder(tmp_path / "r.mp4", seconds=0.5, fps=30, size=(32, 24))
    img = np.zeros((24, 32, 3), np.uint8)
    results = [rec.write(img, t / 30) for t in range(30)]
    rec.close()
    assert results[0] and not results[-1]


# ─────────────────────────────────────────────────────────────────────────
# MediaPipe on real frames (optional)
# ─────────────────────────────────────────────────────────────────────────

def test_mediapipe_detector_on_blank_frame():
    try:
        from detection.mediapipe_detector import MediaPipeFaceEyeDetector
        det = MediaPipeFaceEyeDetector()
    except DetectorUnavailable as exc:
        pytest.skip(f"MediaPipe unavailable: {exc}")
    r = det.detect(np.zeros((480, 640, 3), np.uint8))
    assert not r.face_detected and r.detector_name == "mediapipe"
    det.close()


@pytest.mark.skipif(not os.environ.get("IHEALTH_TEST_VIDEO"), reason="set IHEALTH_TEST_VIDEO to a face video")
def test_mediapipe_detector_on_real_video():
    from tools.evaluate_video import run
    res = run(os.environ["IHEALTH_TEST_VIDEO"])
    assert res["face_frames"] >= 0.9 * res["frames"]
    assert res["complete"] >= 1
