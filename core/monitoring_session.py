"""
core/monitoring_session.py
──────────────────────────
The heart of iHealth: turns per-frame detection results into statistics.

S4 spread this logic over ``CameraScreen._update_frame`` (UI code), which
made it impossible to test and caused several bugs.  ``MonitoringSession``
is plain Python — no Kivy, no camera — and is driven by
:class:`detection.base.DetectionResult` objects, so the whole pipeline can
be unit-tested with hand-made results and fake clocks.

Per update it:
1. determines presence (face seen recently?),
2. pauses blink/distance monitoring while a 20-20-20 break is active,
3. feeds eye state to the BlinkCounter and face width to the
   DistanceEstimator — **both every frame** (bug B6: S4 ran only one),
4. attributes elapsed time to active / away / break,
5. records completed & skipped breaks (bug B3),
6. takes 1-Hz samples for averages and the database (bugs B5, B7),
7. flushes everything to SQLite every ``save_interval_seconds``.

Thread-safety: the camera worker thread calls :meth:`process`; the UI thread
calls :meth:`skip_break`, :meth:`start_calibration` and :meth:`snapshot`.
All of them take ``self._lock``.

The session lives for the whole app run (bug B4: S4 restarted the session
every time the user came back from the dashboard).
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from database.database_manager import DatabaseManager
from detection.base import DetectionResult
from features.blink_counter import BlinkCounter
from features.blink_detector import BlinkCalibration, BlinkCalibrator, BlinkDetector, BlinkFrame
from features.break_reminder import BreakEvent, BreakReminder
from features.distance_estimator import DistanceCalibration, DistanceEstimator
from features.presence_tracker import PresenceTracker
from features.stats_tracker import StatsTracker
from utils.config import AppConfig

log = logging.getLogger("iHealth.session")

CALIBRATION_SETTING = "distance_calibration"
BLINK_CALIBRATION_SETTING = "blink_calibration"


@dataclass(frozen=True)
class MonitoringSnapshot:
    """Immutable view of the current state, safe to hand to the UI thread."""
    session_id: Optional[int]
    present: bool
    face_detected: bool
    eyes_open: Optional[bool]
    distance_cm: Optional[float]
    too_close: bool
    distance_calibrated: bool
    bpm: Optional[float]                 # None = still measuring
    bpm_observed_secs: float
    total_blinks: int
    blink_flash: bool
    active_secs: float
    away_secs: float
    break_secs: float
    break_active: bool
    break_remaining: int
    next_break_in: int
    breaks_completed: int
    breaks_skipped: int
    avg_distance_cm: Optional[float]
    avg_bpm: Optional[float]
    calibration_state: str
    calibration_progress: float
    calibration_message: str
    persistence_error: Optional[str]
    # ── Phase 3: landmark eye tracking ──────────────────────────────────
    landmark_mode: bool = False          # EAR measurements available (MediaPipe)
    tracking_status: str = "no_face"     # tracking | learning | unreliable | no_face | paused
    tracking_message: str = ""
    left_eye_state: str = "unavailable"  # open | partial | closed | unavailable
    right_eye_state: str = "unavailable"
    left_ear: Optional[float] = None
    right_ear: Optional[float] = None
    left_openness: Optional[float] = None
    right_openness: Optional[float] = None
    openness: Optional[float] = None
    detection_quality: Optional[float] = None
    quality_issues: tuple = ()
    last_blink_ms: Optional[float] = None
    last_event_kind: str = ""
    partial_blinks: int = 0
    long_closures: int = 0
    rejected_events: int = 0
    blink_calibrated: bool = False
    blink_cal_phase: str = "idle"        # idle | open | blink | done | failed
    blink_cal_progress: float = 0.0
    blink_cal_message: str = ""
    blink_cal_seen: int = 0
    demo: bool = False                   # True = prerecorded video, never stored


class MonitoringSession:
    def __init__(
        self,
        db: Optional[DatabaseManager],
        config: Optional[AppConfig] = None,
        mono_clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        profile_id: Optional[int] = None,
        demo: bool = False,
    ):
        self.config = config or AppConfig()
        self.db = db
        self.profile_id = profile_id
        # Calibration is personal: one per profile (global key before accounts).
        self._calibration_key = (CALIBRATION_SETTING if profile_id is None
                                 else f"{CALIBRATION_SETTING}:{profile_id}")
        self._blink_cal_key = (BLINK_CALIBRATION_SETTING if profile_id is None
                               else f"{BLINK_CALIBRATION_SETTING}:{profile_id}")
        # Demo mode (prerecorded video): measurements are shown but never saved.
        self.demo = demo
        self._mono = mono_clock
        self._wall = wall_clock
        self._lock = threading.RLock()

        calibration = self._load_calibration()
        self.blinks = BlinkCounter(self.config.blink)
        self.blink_detector = BlinkDetector(self.config.blink, None if demo else self._load_blink_calibration())
        self.blink_calibrator = BlinkCalibrator(self.config.blink)
        self._blink_frame: Optional[BlinkFrame] = None
        self._landmark_mode = False
        self._detection_quality: Optional[float] = None
        self._quality_issues: tuple = ()
        self._last_event_kind = ""
        self.distance = DistanceEstimator(self.config.distance, calibration)
        self.presence = PresenceTracker(self.config.presence)
        self.stats = StatsTracker()
        self.reminder = BreakReminder(self.config.breaks, now=self._mono())

        self.session_id: Optional[int] = None
        self.detector_name = ""
        self.persistence_error: Optional[str] = None
        self._ended = False
        self._started = False

        self._pending_samples: list[tuple] = []
        self._pending_blinks: list[tuple] = []
        self._pending_breaks: list[tuple] = []
        self._last_sample = 0.0
        self._last_save = 0.0
        self._last_blink_mono: Optional[float] = None
        self._last_eyes_open: Optional[bool] = None
        self._last_face = False
        self._calibration_saved_state = self.distance.calibration_state

    # ──────────────────────────────────────────────────────────────────────
    # Lifecycle
    # ──────────────────────────────────────────────────────────────────────

    def start(self, detector_name: str = "") -> None:
        with self._lock:
            if self._started:
                return
            mono, wall = self._mono(), self._wall()
            self.detector_name = detector_name
            self.stats.start_session(wall_now=wall, mono_now=mono)
            self.reminder.reset(mono)
            self.blinks.reset()
            self.presence.reset()
            self._last_sample = mono
            self._last_save = mono
            if self.db is not None:
                try:
                    self.session_id = self.db.create_session(wall, detector_name, self.profile_id)
                except sqlite3.Error as exc:
                    self.persistence_error = f"Could not create session in database: {exc}"
                    log.error(self.persistence_error)
            self._started = True

    def set_detector_name(self, name: str) -> None:
        with self._lock:
            self.detector_name = name

    def end(self) -> None:
        """Finish the session and persist it. Safe to call more than once (B11)."""
        with self._lock:
            if self._ended or not self._started:
                return
            self._ended = True
            mono = self._mono()
            if self.reminder.should_show_break():
                # App closed during a break → record it as skipped (user left early).
                self._handle_break_event(self.reminder.skip_break(mono), mono)
            self.stats.end_session(wall_now=self._wall(), mono_now=mono)
            self.flush()
            if self.db is not None and self.session_id is not None:
                try:
                    self.db.discard_if_empty(self.session_id)
                except sqlite3.Error as exc:
                    log.error("discard_if_empty failed: %s", exc)

    # ──────────────────────────────────────────────────────────────────────
    # Main update (camera worker thread)
    # ──────────────────────────────────────────────────────────────────────

    def process(self, detection: Optional[DetectionResult], now: Optional[float] = None
                ) -> MonitoringSnapshot:
        """
        Feed one detection result (None = no frame / no detector / break).
        Returns the updated snapshot.
        """
        with self._lock:
            now = self._mono() if now is None else now
            if not self._started or self._ended:
                return self._snapshot(now)

            face = bool(detection and detection.face_detected)
            present = self.presence.update(face, now)
            self._last_face = face

            if self.reminder.should_show_break():
                # Monitoring paused during the 20-20-20 break.
                self.blinks.mark_unobserved()
                self.blink_detector.pause()
                self._blink_frame = None
                self._last_eyes_open = None
                category = "break"
            else:
                self.reminder.set_user_present(present, now)
                if detection is not None:
                    self._landmark_mode = detection.detector_name == "mediapipe"
                self._detection_quality = detection.quality if detection is not None else None
                self._quality_issues = detection.quality_issues if detection is not None else ()
                if detection is not None and detection.detector_name == "mediapipe":
                    self._process_landmarks(detection if face else None, now)
                elif face and detection is not None and detection.eyes_open is not None:
                    # Haar fallback: S4/Phase-2 open/closed logic.
                    self._blink_frame = None
                    self._last_eyes_open = detection.eyes_open
                    if self.blinks.update(detection.eyes_open, now):
                        self._last_blink_mono = now
                        self._last_event_kind = "complete"
                        self._pending_blinks.append(
                            (self._wall_at(now), round((self.blinks.last_blink_duration or 0) * 1000, 1))
                        )
                else:
                    self._blink_frame = None
                    self._last_eyes_open = None
                    self.blinks.mark_unobserved()

                if detection is not None:
                    self.distance.update(detection.face_width_px, detection.frame_width, now)
                else:
                    self.distance.update(None, 0, now)
                self._maybe_save_calibration()
                category = "active" if present else "away"

            self.stats.advance_time(category, now)
            self._handle_break_event(self.reminder.tick(now), now)
            self.stats.set_blink_totals(self.blinks.total_blinks, self.blinks.long_closures)
            self._maybe_sample(now, present)

            if now - self._last_save >= self.config.persistence.save_interval_seconds:
                self.flush()
                self._last_save = now
            return self._snapshot(now)

    # ──────────────────────────────────────────────────────────────────────
    # UI-thread commands
    # ──────────────────────────────────────────────────────────────────────

    def skip_break(self) -> bool:
        with self._lock:
            now = self._mono()
            event = self.reminder.skip_break(now)
            self._handle_break_event(event, now)
            return event is not None

    def start_break_now(self) -> bool:
        """User asked for a break now ('Take a break' quick action)."""
        with self._lock:
            now = self._mono()
            self.stats.advance_time("active" if self.presence.is_present(now) else "away", now)
            event = self.reminder.start_break_now(now)
            self._handle_break_event(event, now)
            return event is not None

    def reset_calibration(self) -> None:
        """Return to the S4 default distance constants."""
        with self._lock:
            self.distance.calibration = DistanceCalibration.default(self.config.distance)
            self.distance.calibration_state = "idle"
            self.distance.calibration_message = "Calibration reset to defaults."
            self._calibration_saved_state = "idle"
            if self.db is not None:
                try:
                    self.db.delete_setting(self._calibration_key)
                except sqlite3.Error as exc:
                    self.persistence_error = f"Could not reset calibration: {exc}"

    def start_calibration(self, known_distance_cm: float) -> None:
        with self._lock:
            self.distance.start_calibration(known_distance_cm)
            self._calibration_saved_state = "collecting"

    def cancel_calibration(self) -> None:
        with self._lock:
            self.distance.cancel_calibration()

    # ── Personal blink calibration (Phase 3) ────────────────────────────

    @property
    def blink_calibration(self) -> Optional[BlinkCalibration]:
        return self.blink_detector.calibration

    def start_blink_calibration(self) -> None:
        with self._lock:
            self.blink_calibrator.start(self._mono())

    def cancel_blink_calibration(self) -> None:
        with self._lock:
            self.blink_calibrator.cancel()

    def reset_blink_calibration(self) -> None:
        with self._lock:
            self.blink_detector.set_calibration(None)
            self.blink_calibrator.cancel()
            if self.db is not None and not self.demo:
                try:
                    self.db.delete_setting(self._blink_cal_key)
                except sqlite3.Error as exc:
                    self.persistence_error = f"Could not reset blink calibration: {exc}"

    def _load_blink_calibration(self) -> Optional[BlinkCalibration]:
        if self.db is None:
            return None
        try:
            data = self.db.get_setting(self._blink_cal_key)
            return BlinkCalibration.from_dict(data) if data else None
        except (sqlite3.Error, KeyError, TypeError, ValueError) as exc:
            log.warning("Ignoring invalid blink calibration: %s", exc)
            return None

    def _process_landmarks(self, detection: Optional[DetectionResult], now: float) -> None:
        """MediaPipe path: robust blink state machine on per-eye EAR."""
        cal = self.blink_calibrator
        if cal.active:
            cal.update(detection, now)
            if cal.phase == "done" and cal.result and cal.result.calibration:
                self.blink_detector.set_calibration(cal.result.calibration)
                if self.db is not None and not self.demo:
                    try:
                        self.db.set_setting(self._blink_cal_key, cal.result.calibration.to_dict())
                    except sqlite3.Error as exc:
                        self.persistence_error = f"Could not save blink calibration: {exc}"
            # Blinks made for the calibration are not counted as real blinks.
            self.blink_detector.pause()
            self._blink_frame = self.blink_detector.update(detection, now)
            self.blinks.mark_unobserved()
            self._last_eyes_open = None
            return

        frame = self.blink_detector.update(detection, now)
        self._blink_frame = frame
        if frame.observed:
            self.blinks.observe(now)
        else:
            self.blinks.mark_unobserved()
        if frame.openness is not None:
            self._last_eyes_open = frame.openness >= self.config.blink.closed_openness
        else:
            self._last_eyes_open = None
        ev = frame.event
        if ev is None:
            return
        self._last_event_kind = ev.kind
        if ev.kind == "complete":
            self.blinks.record_blink(ev.duration, now)
            self._last_blink_mono = now
            self._pending_blinks.append((self._wall_at(ev.end), round(ev.duration * 1000, 1)))
        elif ev.kind == "long_closure":
            self.blinks.record_long_closure()

    def snapshot(self) -> MonitoringSnapshot:
        with self._lock:
            return self._snapshot(self._mono())

    def history(self, limit: Optional[int] = 200) -> list[dict]:
        if self.db is None:
            return []
        try:
            return self.db.list_sessions(limit=limit, profile_id=self.profile_id)
        except sqlite3.Error as exc:
            log.error("Could not load history: %s", exc)
            return []

    # ──────────────────────────────────────────────────────────────────────
    # Persistence
    # ──────────────────────────────────────────────────────────────────────

    def flush(self) -> None:
        """Write the summary + buffered rows in one transaction."""
        with self._lock:
            if self.db is None or self.session_id is None:
                return
            snap = self.stats.snapshot()
            if snap.ended_at_wall is None:
                snap.ended_at_wall = self._wall()
            try:
                self.db.save_session_progress(
                    self.session_id, snap,
                    samples=self._pending_samples, blinks=self._pending_blinks,
                    breaks=self._pending_breaks, detector=self.detector_name or None,
                )
            except sqlite3.Error as exc:
                # Keep buffers so the next attempt can still save them.
                self.persistence_error = f"Saving statistics failed: {exc}"
                log.error(self.persistence_error)
                return
            self.persistence_error = None
            self._pending_samples.clear()
            self._pending_blinks.clear()
            self._pending_breaks.clear()

    # ──────────────────────────────────────────────────────────────────────
    # Internals
    # ──────────────────────────────────────────────────────────────────────

    def _wall_at(self, mono_ts: float) -> float:
        """Convert a monotonic timestamp to wall-clock time."""
        return self._wall() - (self._mono() - mono_ts)

    def _handle_break_event(self, event: Optional[BreakEvent], now: float) -> None:
        if event is None or event.kind == "started":
            if event is not None:
                self.blinks.mark_unobserved()
            return
        self.stats.record_break(event.kind)
        assert event.ended_at is not None
        self._pending_breaks.append((
            self._wall_at(event.started_at), self._wall_at(event.ended_at),
            round(event.duration, 1), event.kind,
        ))
        # Attribute time up to the end of the break (matters for skips from the UI).
        self.stats.advance_time("break", now)

    def _maybe_sample(self, now: float, present: bool) -> None:
        if now - self._last_sample < self.config.persistence.sample_interval_seconds:
            return
        self._last_sample = now
        monitoring = present and not self.reminder.should_show_break()
        bpm = self.blinks.get_bpm_or_none(now) if monitoring else None
        dist = self.distance.current_distance if monitoring else None
        self.stats.record_bpm(bpm)
        self.stats.record_distance(dist)
        self._pending_samples.append((self._wall_at(now), dist, bpm, int(present)))

    def _load_calibration(self) -> Optional[DistanceCalibration]:
        if self.db is None:
            return None
        try:
            data = self.db.get_setting(self._calibration_key)
            return DistanceCalibration.from_dict(data) if data else None
        except (sqlite3.Error, KeyError, TypeError, ValueError) as exc:
            log.warning("Ignoring invalid stored calibration: %s", exc)
            return None

    def _maybe_save_calibration(self) -> None:
        state = self.distance.calibration_state
        if state == self._calibration_saved_state:
            return
        self._calibration_saved_state = state
        if state == "done" and self.db is not None:
            try:
                self.db.set_setting(self._calibration_key, self.distance.calibration.to_dict())
            except sqlite3.Error as exc:
                self.persistence_error = f"Could not save calibration: {exc}"

    def _snapshot(self, now: float) -> MonitoringSnapshot:
        s = self.stats
        present = self.presence.is_present(now)
        monitoring = present and not self.reminder.should_show_break()
        return MonitoringSnapshot(
            session_id=self.session_id,
            present=present,
            face_detected=self._last_face,
            eyes_open=self._last_eyes_open,
            distance_cm=self.distance.current_distance if monitoring else None,
            too_close=self.distance.too_close and monitoring,
            distance_calibrated=self.distance.calibration.calibrated,
            bpm=self.blinks.get_bpm_or_none(now) if monitoring else None,
            bpm_observed_secs=round(self.blinks.observed_seconds_in_window(now), 1),
            total_blinks=self.blinks.total_blinks,
            blink_flash=self._last_blink_mono is not None and now - self._last_blink_mono < 0.4,
            active_secs=s.active_secs,
            away_secs=s.away_secs,
            break_secs=s.break_secs,
            break_active=self.reminder.should_show_break(),
            break_remaining=self.reminder.break_countdown_remaining(now),
            next_break_in=self.reminder.time_until_next_break(now),
            breaks_completed=s.breaks_completed,
            breaks_skipped=s.breaks_skipped,
            avg_distance_cm=s.avg_distance() if s.distance_sample_count else None,
            avg_bpm=s.avg_bpm() if s.bpm_sample_count else None,
            calibration_state=self.distance.calibration_state,
            calibration_progress=self.distance.calibration_progress,
            calibration_message=self.distance.calibration_message,
            persistence_error=self.persistence_error,
            **self._eye_fields(now, monitoring),
        )

    def _eye_fields(self, now: float, monitoring: bool) -> dict:
        f = self._blink_frame if monitoring else None
        bd, cal = self.blink_detector, self.blink_calibrator
        if self.reminder.should_show_break():
            status, message = "paused", "Paused during the break"
        elif cal.active:
            status, message = "calibrating", cal.message
        elif f is not None:
            status, message = f.status, f.message
        elif not self._landmark_mode:
            status = "basic" if self._last_face else "no_face"
            message = "Basic detection (open/closed only)" if self._last_face else "No face detected"
        else:
            status, message = "no_face", "No face detected"
        last_ms = None
        if self.blinks.last_blink_duration is not None:
            last_ms = round(self.blinks.last_blink_duration * 1000)
        return dict(
            landmark_mode=self._landmark_mode,
            tracking_status=status,
            tracking_message=message,
            left_eye_state=f.left.state if f else "unavailable",
            right_eye_state=f.right.state if f else "unavailable",
            left_ear=f.left.ear if f else None,
            right_ear=f.right.ear if f else None,
            left_openness=f.left.openness if f else None,
            right_openness=f.right.openness if f else None,
            openness=f.openness if f else None,
            detection_quality=self._detection_quality if monitoring else None,
            quality_issues=self._quality_issues if monitoring else (),
            last_blink_ms=last_ms,
            last_event_kind=self._last_event_kind,
            partial_blinks=bd.partial_blinks,
            long_closures=self.blinks.long_closures,
            rejected_events=bd.rejected_events,
            blink_calibrated=bd.calibration is not None,
            blink_cal_phase=cal.phase,
            blink_cal_progress=cal.progress(now),
            blink_cal_message=cal.message,
            blink_cal_seen=cal.blinks_seen,
            demo=self.demo,
        )
