"""
core/camera_worker.py
─────────────────────
Background thread: camera capture → detection → monitoring → overlay.

Fixes bug B8 (UI freezes): in S4 ``cap.read()``, two Haar cascades and the
drawing all ran inside a Kivy ``Clock`` callback on the UI thread.  Now this
thread does all of that and publishes only the *latest* result in a
lock-protected slot.  The Kivy main thread picks it up with
:meth:`latest_packet` and does nothing but upload pixels and set labels —
Kivy widgets are never touched from this thread.

Robustness (bug B10)
--------------------
* Detector creation happens here (slow imports/model loading never block
  the UI).  If no detector can start, the camera preview still runs and the
  error message is published for the UI.
* A missing or disconnected camera is retried every few seconds; the
  session keeps running (time is counted as "away / not monitored").
* Any unexpected exception in one iteration is logged and published; the
  loop continues instead of dying silently.
* The camera is released in ``finally`` when the thread stops.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable, Optional

import cv2
import numpy as np

from core.monitoring_session import MonitoringSession, MonitoringSnapshot
from detection.base import DetectionResult
from detection.detector_factory import DetectorChoice, create_detector
from modes.blink_mode import BlinkMode
from modes.distance_mode import DistanceMode
from utils.camera_manager import CameraManager, CameraStatus
from utils.video_source import ClipRecorder, VideoFileSource

log = logging.getLogger("iHealth.camera")


@dataclass(frozen=True)
class FramePacket:
    """What the UI thread receives (immutable)."""
    frame_rgb: Optional[np.ndarray]      # H×W×3 RGB, or None if no image
    snapshot: MonitoringSnapshot
    camera_status: CameraStatus
    camera_message: str
    detector_name: str
    detector_error: Optional[str]
    worker_error: Optional[str]
    seq: int
    detection: Optional[DetectionResult] = None
    fps: float = 0.0                     # processed frames per second
    tracking_stability: float = 0.0      # share of recent frames with a face (0..1)
    # ── Phase 3 ───────────────────────────────────────────────────────────
    detector_notice: Optional[str] = None  # e.g. "fell back to basic detection"
    processing_ms: float = 0.0           # median detector time per frame
    zoomed: bool = False                 # far face: detector works on a zoomed crop
    source: str = "live"                 # "live" | "demo"
    source_name: str = ""                # demo video file name
    # Openness trace for the live graph: ((age_s, openness|None), …) newest last
    trace: tuple = ()
    markers: tuple = ()                  # ((age_s, kind), …) blink events in the trace
    recording_remaining: Optional[float] = None
    recording_path: Optional[str] = None
    recording_error: Optional[str] = None


class CameraWorker(threading.Thread):
    def __init__(
        self,
        session: MonitoringSession,
        camera: Optional[CameraManager] = None,
        detector_factory: Callable[[], DetectorChoice] = create_detector,
    ):
        super().__init__(name="iHealth-camera", daemon=True)
        self.session = session
        self.camera = camera or CameraManager(session.config.camera)
        self._detector_factory = detector_factory
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._packet: Optional[FramePacket] = None
        self._seq = 0

        self._views = {"distance": DistanceMode(), "blink": BlinkMode()}
        # Written by the UI thread; a single str assignment is atomic in CPython.
        self.view_mode = "distance"

        # Written by the UI thread (simple attribute assignments are atomic).
        self.mirror = True
        self._reopen_requested = threading.Event()
        self._fps = 0.0
        self._last_frame_t: Optional[float] = None
        self._face_history: deque[bool] = deque(maxlen=45)
        self._last_detection: Optional[DetectionResult] = None
        self.demo = isinstance(self.camera, VideoFileSource)
        self._detector = None
        self.detector_notice: Optional[str] = None
        self._proc_ms: deque[float] = deque(maxlen=60)
        self._trace: deque[tuple[float, Optional[float]]] = deque(maxlen=400)
        self._markers: deque[tuple[float, str]] = deque(maxlen=40)
        self._last_event_obj = None
        self.TRACE_SECONDS = 8.0
        # Demo clip recording (requested by the UI thread)
        self._record_request: Optional[float] = None
        self._recorder: Optional[ClipRecorder] = None
        self.recording_path: Optional[str] = None
        self.recording_error: Optional[str] = None

        self.detector_name = "starting"
        self.detector_error: Optional[str] = None
        self.worker_error: Optional[str] = None

    # ──────────────────────────────────────────────────────────────────────
    # Public API (UI thread)
    # ──────────────────────────────────────────────────────────────────────

    def latest_packet(self) -> Optional[FramePacket]:
        with self._lock:
            return self._packet

    def request_camera(self, index: Optional[int] = None) -> None:
        """Switch to another camera index (or reconnect the current one)."""
        if index is not None:
            self.session.config.camera.camera_index = int(index)
        self._reopen_requested.set()

    def request_recording(self, seconds: float = 30.0) -> None:
        """Record the next N seconds of raw camera frames as a demo video."""
        self.recording_error = None
        self._record_request = float(seconds)

    def stop_recording(self) -> None:
        self._record_request = -1.0

    def stop(self, timeout: float = 3.0) -> None:
        self._stop_event.set()
        if self.is_alive():
            self.join(timeout)

    # ──────────────────────────────────────────────────────────────────────
    # Thread body
    # ──────────────────────────────────────────────────────────────────────

    def run(self) -> None:
        try:
            choice = self._detector_factory()
            self.detector_name = choice.name
            self.detector_error = choice.error
            if choice.error:
                log.error("Detector unavailable: %s", choice.error)
            self.detector_notice = choice.notice
            self.session.set_detector_name(choice.name)
            detector = choice.detector
            self._detector = detector

            min_period = 1.0 / max(1, self.session.config.camera.target_fps)
            last_open_attempt = -1e9

            while not self._stop_event.is_set():
                loop_start = time.monotonic()
                try:
                    if self._reopen_requested.is_set():
                        self._reopen_requested.clear()
                        self.camera.release()
                        self._last_frame_t = None
                        last_open_attempt = -1e9
                    if not self.camera.is_open:
                        if loop_start - last_open_attempt >= self.session.config.camera.reopen_interval_seconds:
                            last_open_attempt = loop_start
                            self.camera.open()
                        if not self.camera.is_open:
                            snap = self.session.process(None)
                            self._publish(None, snap)
                            self._stop_event.wait(0.25)
                            continue

                    frame = self.camera.read()
                    if frame is None:
                        snap = self.session.process(None)
                        self._publish(None, snap)
                        self._stop_event.wait(0.02)
                        continue

                    self._handle_recording(frame, loop_start)
                    if self.mirror:
                        frame = cv2.flip(frame, 1)
                    detection = None
                    if detector is not None and not self.session.reminder.should_show_break():
                        if hasattr(detector, "mirrored"):
                            detector.mirrored = self.mirror
                        detection = detector.detect(frame)
                        self._face_history.append(detection.face_detected)
                        if detection.processing_ms is not None:
                            self._proc_ms.append(detection.processing_ms)
                        notice = getattr(detector, "notice", None)
                        if notice:
                            self.detector_notice = notice
                            self.detector_name = detector.name
                            self.session.set_detector_name(detector.name)
                    self._last_detection = detection
                    self._update_fps(loop_start)
                    snap = self.session.process(detection)
                    self._record_trace(loop_start, snap)
                    self._publish(self._render(frame, detection, snap), snap)
                    self.worker_error = None
                except Exception as exc:     # keep monitoring alive
                    log.exception("Camera loop error")
                    self.worker_error = f"Processing error: {exc}"
                    self._stop_event.wait(0.5)
                    continue

                elapsed = time.monotonic() - loop_start
                if elapsed < min_period:
                    self._stop_event.wait(min_period - elapsed)
        finally:
            self.camera.release()
            if self._recorder is not None:
                self._recorder.close()
                self._recorder = None
            close = getattr(self._detector, "close", None)
            if close:
                try:
                    close()
                except Exception:
                    log.exception("Detector close failed")

    # ──────────────────────────────────────────────────────────────────────

    def _handle_recording(self, raw_frame: np.ndarray, now: float) -> None:
        req = self._record_request
        if req is not None:
            self._record_request = None
            if self._recorder is not None:
                self._recorder.close()
                self.recording_path = str(self._recorder.path)
                self._recorder = None
            if req > 0 and not self.demo:
                from datetime import datetime
                from utils.video_source import demo_videos_dir
                name = f"iHealth demo {datetime.now():%Y-%m-%d %H-%M-%S}.mp4"
                h, w = raw_frame.shape[:2]
                try:
                    self._recorder = ClipRecorder(demo_videos_dir() / name, req,
                                                  self._fps or self.session.config.camera.target_fps, (w, h))
                    self.recording_path = None
                except OSError as exc:
                    self.recording_error = str(exc)
        if self._recorder is not None:
            if not self._recorder.write(raw_frame, now):
                self._recorder.close()
                self.recording_path = str(self._recorder.path)
                self._recorder = None

    def _record_trace(self, now: float, snap: MonitoringSnapshot) -> None:
        self._trace.append((now, snap.openness))
        ev = self.session.blink_detector.last_event
        if ev is not None and ev is not self._last_event_obj:
            self._last_event_obj = ev
            self._markers.append((now, ev.kind))
        cutoff = now - self.TRACE_SECONDS
        while self._trace and self._trace[0][0] < cutoff:
            self._trace.popleft()
        while self._markers and self._markers[0][0] < cutoff:
            self._markers.popleft()

    def _update_fps(self, now: float) -> None:
        if self._last_frame_t is not None:
            dt = now - self._last_frame_t
            if dt > 0:
                inst = 1.0 / dt
                self._fps = inst if self._fps == 0 else 0.9 * self._fps + 0.1 * inst
        self._last_frame_t = now

    def _render(self, frame: np.ndarray, detection, snap: MonitoringSnapshot) -> np.ndarray:
        # During a break the UI shows its own animated break overlay.
        if not snap.break_active:
            view = self._views.get(self.view_mode, self._views["distance"])
            frame = view.draw(frame, detection, snap)
        return cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

    def _publish(self, frame_rgb: Optional[np.ndarray], snap: MonitoringSnapshot) -> None:
        with self._lock:
            self._seq += 1
            self._packet = FramePacket(
                frame_rgb=frame_rgb if frame_rgb is not None else
                (self._packet.frame_rgb if self._packet and self.camera.is_open else None),
                snapshot=snap,
                camera_status=self.camera.status,
                camera_message=self.camera.message,
                detector_name=self.detector_name,
                detector_error=self.detector_error,
                worker_error=self.worker_error,
                seq=self._seq,
                detection=self._last_detection if frame_rgb is not None else None,
                fps=round(self._fps, 1) if self.camera.is_open else 0.0,
                tracking_stability=(sum(self._face_history) / len(self._face_history)
                                    if self._face_history else 0.0),
                detector_notice=self.detector_notice,
                processing_ms=(sorted(self._proc_ms)[len(self._proc_ms) // 2] if self._proc_ms else 0.0),
                zoomed=bool(getattr(self._detector, "zoomed", False)),
                source="demo" if self.demo else "live",
                source_name=self.camera.path.name if self.demo else "",
                trace=self._trace_snapshot(),
                markers=tuple((round(now_ - t, 3), k) for (t, k) in self._markers
                              for now_ in (time.monotonic(),)),
                recording_remaining=(self._recorder.remaining(time.monotonic())
                                     if self._recorder is not None else None),
                recording_path=self.recording_path,
                recording_error=self.recording_error,
            )

    def _trace_snapshot(self) -> tuple:
        if not self._trace:
            return ()
        now = time.monotonic()
        return tuple((round(now - t, 3), o) for (t, o) in self._trace)
