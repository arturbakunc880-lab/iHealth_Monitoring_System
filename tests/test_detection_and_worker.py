"""
Detector loading/error handling, overlays, camera manager failure path and the
background worker thread.

The worker test uses a test-only frame source (numpy images) and a test-only
detector that returns scripted DetectionResults; the production app always
uses the real CameraManager and Haar detector.
"""

import time

import numpy as np
import pytest

from core.camera_worker import CameraWorker
from core.monitoring_session import MonitoringSession
from detection import detector_factory
from detection.base import DetectionResult
from detection.detector_factory import DetectorChoice
from detection.haar_detector import HaarFaceEyeDetector
from modes.blink_mode import BlinkMode
from modes.break_overlay import draw_break_overlay
from modes.distance_mode import DistanceMode
from utils.camera_manager import CameraManager, CameraStatus
from utils.config import AppConfig, CameraConfig


def test_haar_detector_loads_and_handles_frame_without_face():
    d = HaarFaceEyeDetector()
    res = d.detect(np.zeros((480, 640, 3), dtype=np.uint8))
    assert res.face_box is None and res.eyes_open is None and res.frame_width == 640


def test_haar_detector_handles_large_frames():
    d = HaarFaceEyeDetector()
    res = d.detect(np.full((1080, 1920, 3), 127, dtype=np.uint8))
    assert res.frame_width == 1920 and not res.face_detected


def test_factory_reports_missing_cascade_support(monkeypatch):
    import detection.haar_detector as hd
    monkeypatch.delattr(hd.cv2, "CascadeClassifier")
    choice = detector_factory.create_detector(prefer="haar")
    assert choice.detector is None
    assert "opencv-contrib-python>=4.8,<5" in choice.error


def test_camera_manager_reports_missing_camera():
    cam = CameraManager(CameraConfig(camera_index=99))
    assert cam.open() is False
    assert cam.status == CameraStatus.UNAVAILABLE
    assert "No camera found" in cam.message
    assert cam.read() is None
    cam.release()


def test_overlays_draw_without_errors():
    s = MonitoringSession(None)
    s.start("test")
    snap = s.snapshot()
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    d = DetectionResult(640, 480, (200, 100, 200, 200), ((250, 150, 40, 40),), True, "t")
    assert DistanceMode().draw(frame.copy(), d, snap).shape == frame.shape
    assert BlinkMode().draw(frame.copy(), d, snap).shape == frame.shape
    assert BlinkMode().draw(frame.copy(), None, snap).shape == frame.shape
    out = draw_break_overlay(frame, 12, 20)
    assert out.shape == frame.shape and out.any()


# ── Worker thread ──────────────────────────────────────────────────────────

class _FrameSource:
    """Test double with the CameraManager interface."""

    def __init__(self):
        self.status = CameraStatus.NOT_STARTED
        self.message = ""
        self._open = False
        self.released = False

    @property
    def is_open(self):
        return self._open

    def open(self):
        self._open = True
        self.status = CameraStatus.RUNNING
        return True

    def read(self):
        return np.zeros((480, 640, 3), dtype=np.uint8)

    def release(self):
        self._open = False
        self.released = True


class _ScriptedDetector:
    name = "scripted"

    def __init__(self):
        self.i = 0

    def detect(self, frame):
        self.i += 1
        closed = self.i % 30 in (1, 2, 3, 4)          # ~130 ms closure each second
        return DetectionResult(640, 480, (200, 100, 200, 200), (), not closed, self.name)


def test_worker_runs_in_background_and_releases_camera():
    session = MonitoringSession(None, AppConfig())
    session.start()
    source = _FrameSource()
    worker = CameraWorker(session, camera=source,
                          detector_factory=lambda: DetectorChoice(_ScriptedDetector(), "scripted"))
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            p = worker.latest_packet()
            if p and p.snapshot.total_blinks >= 2:
                break
            time.sleep(0.05)
        p = worker.latest_packet()
        assert p is not None and p.frame_rgb is not None and p.frame_rgb.shape == (480, 640, 3)
        assert p.detector_name == "scripted"
        assert p.snapshot.total_blinks >= 2
        assert p.snapshot.distance_cm == pytest.approx(60, abs=1)
    finally:
        worker.stop()
    assert not worker.is_alive()
    assert source.released


def test_worker_survives_missing_detector_and_camera():
    session = MonitoringSession(None, AppConfig(camera=CameraConfig(camera_index=99)))
    session.start()
    worker = CameraWorker(session, detector_factory=lambda: DetectorChoice(None, "none", "boom"))
    worker.start()
    try:
        deadline = time.monotonic() + 5
        p = None
        while time.monotonic() < deadline:
            p = worker.latest_packet()
            if p is not None:
                break
            time.sleep(0.05)
        assert p is not None
        assert p.camera_status == CameraStatus.UNAVAILABLE
        assert p.detector_error == "boom"
        assert p.frame_rgb is None
    finally:
        worker.stop()
    assert not worker.is_alive()


# ── S5 UI support: mirroring, camera switching, fps, tracking stability ────

class _AsymmetricSource(_FrameSource):
    """Left half white, right half black – lets the test see the mirror flip."""

    def __init__(self):
        super().__init__()
        self.opens = 0

    def open(self):
        self.opens += 1
        return super().open()

    def read(self):
        f = np.zeros((480, 640, 3), dtype=np.uint8)
        f[:, :320] = 255
        return f


class _RecordingDetector(_ScriptedDetector):
    def __init__(self):
        super().__init__()
        self.left_means = []

    def detect(self, frame):
        self.left_means.append(float(frame[:, :320].mean()))
        return super().detect(frame)


def _wait_for(pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.03)
    return False


def test_worker_mirror_fps_stability_and_camera_switch():
    session = MonitoringSession(None, AppConfig())
    session.start()
    source, det = _AsymmetricSource(), _RecordingDetector()
    worker = CameraWorker(session, camera=source,
                          detector_factory=lambda: DetectorChoice(det, "scripted"))
    worker.mirror = True
    worker.start()
    try:
        assert _wait_for(lambda: len(det.left_means) > 10)
        assert det.left_means[-1] == 0.0               # mirrored: white half moved right
        p = worker.latest_packet()
        assert p.fps > 0 and p.tracking_stability == 1.0
        assert p.detection is not None and p.detection.face_detected

        worker.mirror = False
        n = len(det.left_means)
        assert _wait_for(lambda: len(det.left_means) > n + 5)
        assert det.left_means[-1] == 255.0             # not mirrored

        opens = source.opens
        worker.request_camera(2)
        assert _wait_for(lambda: source.opens > opens)
        assert session.config.camera.camera_index == 2
    finally:
        worker.stop()
    assert not worker.is_alive() and source.released
