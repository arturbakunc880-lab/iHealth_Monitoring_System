"""
features/blink_detector.py
──────────────────────────
Robust landmark-based blink detection (Phase 3).

Input per frame: a :class:`detection.base.DetectionResult` with per-eye EAR
values and a quality assessment (from the MediaPipe detector).
Output per frame: a :class:`BlinkFrame` with per-eye openness/state and, when
a closing movement has just finished, a :class:`BlinkEvent`.

How a blink is recognised
─────────────────────────
1. **Personal normalisation.**  Each eye's EAR is converted to *openness*
   ``(EAR − closed) / (baseline − closed)``: 1.0 = this person's normal open
   eye, 0.0 = fully closed.  The baseline is a rolling high percentile of
   recent open-eye EAR (adapts to gaze/posture changes) and is anchored to the
   personal calibration.  This removes most person-to-person differences.
2. **State machine with hysteresis** on the combined openness (mean of the
   reliable eyes; one eye alone when the other is not measurable):

       OPEN ──(openness < start)──▶ CLOSING ──(openness > reopen)──▶ OPEN
                                       │ minimum openness decides the kind:
                                       │   < closed  → complete blink
                                       │   ≥ closed  → partial blink
                                       │ closed phase > max → long closure

   Because the eye must rise above ``reopen`` before a new event can start,
   one blink can never be counted twice; a short refractory period also
   absorbs lid flutter.  Exception for fast blinking: if, after a full
   closure, the eye clearly reopens (above ``split_reopen``) and then closes
   fully again, the first blink ends there and a new one starts, so rapid
   blinks that never reach ``reopen`` are still counted one by one.
3. **Rejection rules** — an event is discarded (never counted) when:
   * it is shorter than ``min_close_duration`` (single-frame landmark glitch),
   * detection quality drops for longer than ``max_gap_in_event`` during it,
   * the head rotates more than ``max_pose_change_in_event`` degrees during it
     (nodding changes EAR without a blink),
   * it never closes fully and lasts longer than ``max_partial_event_seconds``
     (looking down at the keyboard, squinting).
4. **No decisions without good data.**  Frames below ``min_quality`` or
   without a reliable eye are *unobserved*; they never produce blinks and are
   excluded from the BPM observation time.

Everything is plain Python driven by timestamps, so it is fully unit-tested
with synthetic EAR sequences (tests/test_blink_detector.py) and evaluated on
real recorded videos (tools/evaluate_video.py).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from detection.base import DetectionResult
from utils.config import BlinkConfig

SIDES = ("left", "right")


@dataclass
class EyeCalibration:
    """Personal EAR levels for one eye."""
    baseline: float               # normal open-eye EAR
    closed: float                 # EAR when fully closed

    def to_dict(self) -> dict:
        return {"baseline": round(self.baseline, 4), "closed": round(self.closed, 4)}

    @classmethod
    def from_dict(cls, d: dict) -> "EyeCalibration":
        return cls(float(d["baseline"]), float(d["closed"]))


@dataclass
class BlinkCalibration:
    left: EyeCalibration
    right: EyeCalibration
    created_at: float = 0.0       # wall-clock seconds
    detector: str = "mediapipe"
    blinks_seen: int = 0

    def to_dict(self) -> dict:
        return {"left": self.left.to_dict(), "right": self.right.to_dict(),
                "created_at": self.created_at, "detector": self.detector,
                "blinks_seen": self.blinks_seen, "version": 1}

    @classmethod
    def from_dict(cls, d: dict) -> "BlinkCalibration":
        return cls(EyeCalibration.from_dict(d["left"]), EyeCalibration.from_dict(d["right"]),
                   float(d.get("created_at", 0.0)), str(d.get("detector", "mediapipe")),
                   int(d.get("blinks_seen", 0)))

    def get(self, side: str) -> EyeCalibration:
        return self.left if side == "left" else self.right


@dataclass(frozen=True)
class BlinkEvent:
    kind: str                     # "complete" | "partial" | "long_closure" | "rejected"
    start: float                  # monotonic seconds
    end: float
    duration: float               # start of closing → reopened
    closed_duration: float        # time spent below the "closed" threshold
    min_openness: float
    eyes: str                     # "both" | "left" | "right"
    reason: str = ""              # why it was rejected (diagnostics / tests)


@dataclass(frozen=True)
class EyeState:
    side: str
    ear: Optional[float]
    openness: Optional[float]     # 0..1 (clipped); None = not measured
    state: str                    # "open" | "partial" | "closed" | "unavailable"
    reliable: bool
    issue: Optional[str] = None


@dataclass(frozen=True)
class BlinkFrame:
    status: str                   # "tracking" | "learning" | "unreliable" | "no_face"
    message: str
    left: EyeState
    right: EyeState
    openness: Optional[float]     # combined openness used for decisions
    in_event: bool
    event: Optional[BlinkEvent] = None   # finished this frame (any kind)
    observed: bool = False        # this frame counts as observed time

    @property
    def counted_blink(self) -> bool:
        return self.event is not None and self.event.kind == "complete"


def _unavailable(side: str, issue: Optional[str] = None) -> EyeState:
    return EyeState(side, None, None, "unavailable", False, issue)


class _EyeBaseline:
    """Rolling percentile of open-eye EAR for one eye."""

    def __init__(self, cfg: BlinkConfig):
        self.cfg = cfg
        self.samples: deque[tuple[float, float]] = deque()

    def add(self, t: float, ear: float) -> None:
        self.samples.append((t, ear))
        cutoff = t - self.cfg.baseline_window_seconds
        while self.samples and self.samples[0][0] < cutoff:
            self.samples.popleft()

    def span(self) -> float:
        return self.samples[-1][0] - self.samples[0][0] if len(self.samples) > 1 else 0.0

    def value(self) -> Optional[float]:
        if len(self.samples) < 5:
            return None
        return float(np.percentile([e for _, e in self.samples], self.cfg.baseline_percentile))

    def clear(self) -> None:
        self.samples.clear()


class BlinkDetector:
    """Per-frame blink state machine (see module docstring)."""

    def __init__(self, config: Optional[BlinkConfig] = None,
                 calibration: Optional[BlinkCalibration] = None):
        self.config = config or BlinkConfig()
        self.calibration = calibration
        self._baselines = {s: _EyeBaseline(self.config) for s in SIDES}
        self.reset()

    # ──────────────────────────────────────────────────────────────────────

    def reset(self) -> None:
        for b in self._baselines.values():
            b.clear()
        self._in_event = False
        self._event_start = 0.0
        self._event_min = 1.0
        self._closed_since: Optional[float] = None
        self._closed_total = 0.0
        self._rebound_t: Optional[float] = None
        self._event_eyes: set[str] = set()
        self._event_pose: Optional[tuple[float, float]] = None
        self._event_pose_change = 0.0
        self._last_good_t: Optional[float] = None
        self._last_event_end = -1e9
        self._learning_started: Optional[float] = None
        self._ever_learned = False
        self._hold_until = -1e9
        self._event_samples: dict[str, list[tuple[float, float]]] = {s: [] for s in SIDES}
        self.complete_blinks = 0
        self.partial_blinks = 0
        self.long_closures = 0
        self.rejected_events = 0
        self.last_event: Optional[BlinkEvent] = None

    def pause(self) -> None:
        """Monitoring paused (break, calibration): drop any blink in progress."""
        if self._in_event:
            self._in_event = False
            self._closed_since = None
        self._last_good_t = None

    def set_calibration(self, calibration: Optional[BlinkCalibration]) -> None:
        self.calibration = calibration
        for b in self._baselines.values():
            b.clear()
        self._abort_event()

    # ──────────────────────────────────────────────────────────────────────

    def baseline(self, side: str) -> Optional[float]:
        """Current open-eye EAR reference for one eye."""
        rolling = self._baselines[side].value()
        cal = self.calibration.get(side) if self.calibration else None
        if cal is None:
            return rolling
        if rolling is None:
            return cal.baseline
        lim = self.config.baseline_drift_limit
        return float(min(max(rolling, cal.baseline * (1 - lim)), cal.baseline * (1 + lim)))

    def closed_level(self, side: str, baseline: float) -> float:
        cal = self.calibration.get(side) if self.calibration else None
        if cal is not None:
            # Keep the calibrated closed level below the current baseline.
            return min(cal.closed, baseline * 0.6)
        return baseline * self.config.default_closed_ratio

    def openness(self, side: str, ear: float) -> Optional[float]:
        base = self.baseline(side)
        if base is None or base <= 1e-6:
            return None
        closed = self.closed_level(side, base)
        span = base - closed
        if span <= 1e-6:
            return None
        return (ear - closed) / span

    def _eye_state(self, o: Optional[float]) -> str:
        if o is None:
            return "unavailable"
        c = self.config
        if o < c.closed_openness:
            return "closed"
        if o < c.event_start_openness:
            return "partial"
        return "open"

    # ──────────────────────────────────────────────────────────────────────

    def update(self, det: Optional[DetectionResult], now: float) -> BlinkFrame:
        c = self.config
        if det is None or not det.face_detected:
            ev = self._handle_bad_frame(now)
            return BlinkFrame("no_face", "No face detected", _unavailable("left"),
                              _unavailable("right"), None, self._in_event, ev, False)

        quality_ok = det.quality is None or det.quality >= c.min_quality
        eyes = {"left": det.left_eye, "right": det.right_eye}
        states: dict[str, EyeState] = {}
        values: dict[str, float] = {}
        usable_sides: set[str] = set()
        for side in SIDES:
            obs = eyes[side]
            if obs is None or obs.ear is None:
                states[side] = _unavailable(side, obs.issue if obs else "not found")
                continue
            usable = obs.reliable and quality_ok
            o = self.openness(side, obs.ear)
            if usable:
                usable_sides.add(side)
                if o is not None:
                    values[side] = o
            states[side] = EyeState(
                side, obs.ear, None if o is None else float(min(1.2, max(0.0, o))),
                self._eye_state(o) if usable else "unavailable", usable,
                None if usable else (obs.issue or "low detection quality"))

        # Baseline learning uses reliable frames outside blink events only.
        # (During a hold after a gaze change every reliable frame is used, so
        # the baseline catches up with the new eye opening quickly.)
        holding = now < self._hold_until
        for side in usable_sides:
            ear = eyes[side].ear
            if self._in_event:
                self._event_samples[side].append((now, ear))
            else:
                o = values.get(side)
                if holding or o is None or o >= c.event_start_openness:
                    self._baselines[side].add(now, ear)

        if not usable_sides:
            reason = det.quality_issues[0] if det.quality_issues else "Eyes not measurable"
            ev = self._handle_bad_frame(now)
            return BlinkFrame("unreliable", reason, states["left"], states["right"], None,
                              self._in_event, ev, False)

        if not self._learned() or not values:
            if self._learning_started is None:
                self._learning_started = now
            self._last_good_t = now
            return BlinkFrame("learning", "Learning your normal eye openness…",
                              states["left"], states["right"], None, False, None, False)
        self._ever_learned = True
        if holding:
            self._last_good_t = now
            return BlinkFrame("tracking", "Adapting to your new eye position…",
                              states["left"], states["right"],
                              float(np.mean(list(values.values()))), False, None, True)

        combined = float(np.mean(list(values.values())))
        event = self._advance(combined, set(values), det, now)
        self._last_good_t = now
        msg = "Tracking" if len(values) == 2 else f"Tracking with {next(iter(values))} eye only"
        return BlinkFrame("tracking", msg, states["left"], states["right"], combined,
                          self._in_event, event, True)

    # ──────────────────────────────────────────────────────────────────────

    def _learned(self) -> bool:
        if self.calibration is not None or self._ever_learned:
            return True
        return any(b.span() >= self.config.learning_seconds and b.value() is not None
                   for b in self._baselines.values())

    def _handle_bad_frame(self, now: float) -> Optional[BlinkEvent]:
        """Unusable frame: tolerate a short gap inside an event, else abort it."""
        if self._in_event and self._last_good_t is not None:
            if now - self._last_good_t > self.config.max_gap_in_event:
                return self._abort_event(now, "tracking lost during blink")
        return None

    def _abort_event(self, now: Optional[float] = None, reason: str = "") -> Optional[BlinkEvent]:
        if not self._in_event:
            return None
        self._in_event = False
        self._closed_since = None
        self.rejected_events += 1
        end = now if now is not None else self._event_start
        ev = BlinkEvent("rejected", self._event_start, end, end - self._event_start,
                        self._closed_total, self._event_min, self._eyes_label(), reason)
        self.last_event = ev
        self._last_event_end = end
        return ev

    def _eyes_label(self) -> str:
        if self._event_eyes == {"left", "right"}:
            return "both"
        return next(iter(self._event_eyes)) if self._event_eyes else "both"

    def _advance(self, o: float, eyes: set[str], det: DetectionResult, now: float) -> Optional[BlinkEvent]:
        c = self.config
        pose = (det.head_yaw, det.head_pitch)

        if not self._in_event:
            if o < c.event_start_openness and now - self._last_event_end >= c.refractory_seconds:
                start = self._last_good_t if self._last_good_t is not None else now
                # Closing started between the previous frame and this one.
                self._start_event((start + now) / 2, o, eyes, pose, now)
            return None

        # Inside an event.
        self._event_min = min(self._event_min, o)
        self._event_eyes |= eyes
        if self._event_pose is not None and None not in pose:
            change = max(abs(pose[0] - self._event_pose[0]), abs(pose[1] - self._event_pose[1]))
            self._event_pose_change = max(self._event_pose_change, change)
        if o < c.closed_openness:
            if self._rebound_t is not None:
                # Fast blinking: after a full closure the eye clearly reopened
                # and has now closed fully again → that was one blink, and a
                # new one has started (the eye never reached ``reopen``).
                ev = self._finish_event(self._rebound_t)
                self._start_event(self._rebound_t, o, eyes, pose, now)
                return ev
            if self._closed_since is None:
                self._closed_since = now
        elif self._closed_since is not None:
            self._closed_total += now - self._closed_since
            self._closed_since = None
        if (self._rebound_t is None and self._event_min < c.closed_openness
                and o >= c.split_reopen_openness):
            self._rebound_t = now

        # Head motion can fake a shallow EAR dip, but not a full lid closure:
        # reject moving events unless the eye clearly closed (or motion is extreme).
        if (self._event_pose_change > c.max_pose_change_in_event
                and (self._event_min >= c.closed_openness
                     or self._event_pose_change > 2 * c.max_pose_change_in_event)):
            return self._abort_event(now, "head moved during blink")
        if (self._event_min >= c.closed_openness
                and now - self._event_start > c.max_partial_event_seconds):
            # Slow lowering of the lids without closing: gaze change, not a blink.
            ev = self._abort_event(now, "gaze change / squint")
            # Re-anchor the baseline on the new eye opening (e.g. reading,
            # looking down at the keyboard) and pause event detection briefly.
            for side in SIDES:
                if self._event_samples[side]:
                    self._baselines[side].clear()
                    for ts, ear in self._event_samples[side]:
                        self._baselines[side].add(ts, ear)
            self._hold_until = now + 0.5
            return ev

        if o <= c.reopen_openness:
            return None

        return self._finish_event(now)

    def _start_event(self, start: float, o: float, eyes: set[str], pose, now: float) -> None:
        self._in_event = True
        self._event_start = start
        self._event_min = o
        self._closed_total = 0.0
        self._closed_since = now if o < self.config.closed_openness else None
        self._rebound_t = None
        self._event_eyes = set(eyes)
        self._event_samples = {s: [] for s in SIDES}
        self._event_pose = pose if None not in pose else None
        self._event_pose_change = 0.0

    def _finish_event(self, end: float) -> BlinkEvent:
        """The eye reopened at ``end``: classify and count the event."""
        c = self.config
        if self._closed_since is not None:
            self._closed_total += max(0.0, end - self._closed_since)
            self._closed_since = None
        duration = end - self._event_start
        self._in_event = False
        self._last_event_end = end

        if duration < c.min_close_duration:
            kind, reason = "rejected", "too short (noise)"
            self.rejected_events += 1
        elif self._event_min < c.closed_openness:
            if self._closed_total > c.max_close_duration:
                kind, reason = "long_closure", ""
                self.long_closures += 1
            else:
                kind, reason = "complete", ""
                self.complete_blinks += 1
        else:
            kind, reason = "partial", ""
            self.partial_blinks += 1
        ev = BlinkEvent(kind, self._event_start, end, duration, self._closed_total,
                        self._event_min, self._eyes_label(), reason)
        self.last_event = ev
        return ev


# ═════════════════════════════════════════════════════════════════════════
# Personal calibration
# ═════════════════════════════════════════════════════════════════════════

@dataclass
class CalibrationResult:
    ok: bool
    message: str
    calibration: Optional[BlinkCalibration] = None
    details: dict = field(default_factory=dict)


class BlinkCalibrator:
    """Two-step personal calibration.

    Step 1 – *open* (``open_seconds``): look at the screen normally.  We learn
    each eye's normal openness and check that tracking is stable.
    Step 2 – *blink* (``blink_seconds``): blink fully a few times.  We measure
    how far *your* eyes close, so complete and partial blinks can be told
    apart for you personally.

    Calibration fails with a clear explanation when the face is not tracked
    reliably, the open-eye values are implausible or unstable, or no clear
    blinks are seen.
    """

    def __init__(self, config: Optional[BlinkConfig] = None, open_seconds: float = 4.0,
                 blink_seconds: float = 7.0, blinks_required: int = 3):
        self.config = config or BlinkConfig()
        self.open_seconds = open_seconds
        self.blink_seconds = blink_seconds
        self.blinks_required = blinks_required
        self.phase = "idle"           # idle | open | blink | done | failed
        self.message = ""
        self.result: Optional[CalibrationResult] = None
        self._t0 = 0.0
        self._frames = 0
        self._good = 0
        self._open: dict[str, list[float]] = {s: [] for s in SIDES}
        self._blink_detector: Optional[BlinkDetector] = None
        self._mins: dict[str, list[float]] = {s: [] for s in SIDES}
        self._cur_min: dict[str, float] = {}
        self._blinks = 0

    # ──────────────────────────────────────────────────────────────────────

    def start(self, now: float) -> None:
        self.phase = "open"
        self.message = "Look at the screen normally"
        self.result = None
        self._t0 = now
        self._frames = self._good = 0
        self._open = {s: [] for s in SIDES}
        self._mins = {s: [] for s in SIDES}
        self._cur_min = {}
        self._blinks = 0

    def cancel(self) -> None:
        self.phase = "idle"
        self.message = ""

    @property
    def active(self) -> bool:
        return self.phase in ("open", "blink")

    def progress(self, now: float) -> float:
        if self.phase == "open":
            return min(1.0, (now - self._t0) / self.open_seconds) * 0.4
        if self.phase == "blink":
            return 0.4 + min(1.0, (now - self._t0) / self.blink_seconds) * 0.6
        return 1.0 if self.phase == "done" else 0.0

    @property
    def blinks_seen(self) -> int:
        return self._blinks

    # ──────────────────────────────────────────────────────────────────────

    def update(self, det: Optional[DetectionResult], now: float) -> None:
        if self.phase == "open":
            self._update_open(det, now)
        elif self.phase == "blink":
            self._update_blink(det, now)

    def _usable(self, det: Optional[DetectionResult]) -> dict[str, float]:
        if det is None or not det.face_detected:
            return {}
        if det.quality is not None and det.quality < self.config.min_quality:
            return {}
        out = {}
        for side, obs in (("left", det.left_eye), ("right", det.right_eye)):
            if obs is not None and obs.reliable and obs.ear is not None:
                out[side] = obs.ear
        return out

    def _update_open(self, det, now: float) -> None:
        self._frames += 1
        vals = self._usable(det)
        if vals:
            self._good += 1
            for s, e in vals.items():
                self._open[s].append(e)
        if now - self._t0 < self.open_seconds:
            return
        # Evaluate step 1.
        share = self._good / max(1, self._frames)
        if self._frames < 10 or share < 0.7:
            return self._fail(
                f"Your face was tracked reliably only {share:.0%} of the time. "
                "Face the camera, improve the lighting and try again.", share=share)
        baselines = {}
        for s in SIDES:
            v = np.array(self._open[s])
            if len(v) < max(8, 0.5 * self._good):
                continue
            base = float(np.percentile(v, self.config.baseline_percentile))
            upper = v[v >= np.percentile(v, 40)]
            spread = float(np.std(upper) / base) if base > 0 else 1.0
            if not 0.12 <= base <= 0.55:
                return self._fail("Eye measurements look implausible (very narrow or very wide). "
                                  "Check that glasses do not reflect light into the camera.",
                                  baseline=base)
            if spread > 0.10:
                return self._fail("Eye measurements were unstable. Keep your head still and look "
                                  "at the screen during calibration.", spread=spread)
            baselines[s] = base
        if not baselines:
            return self._fail("Your eyes were not measured reliably. Face the camera and try again.")
        if len(baselines) == 1:
            only = next(iter(baselines.values()))
            baselines = {s: baselines.get(s, only) for s in SIDES}
        self._baselines = baselines
        cal = BlinkCalibration(
            EyeCalibration(baselines["left"], baselines["left"] * self.config.default_closed_ratio),
            EyeCalibration(baselines["right"], baselines["right"] * self.config.default_closed_ratio))
        self._blink_detector = BlinkDetector(self.config, cal)
        self.phase = "blink"
        self.message = f"Now blink fully {self.blinks_required} times"
        self._t0 = now

    def _update_blink(self, det, now: float) -> None:
        assert self._blink_detector is not None
        vals = self._usable(det)
        frame = self._blink_detector.update(det, now)
        if frame.in_event:
            for s, e in vals.items():
                self._cur_min[s] = min(self._cur_min.get(s, 9.9), e)
        if frame.event is not None:
            if frame.event.kind in ("complete", "long_closure", "partial") and frame.event.min_openness < 0.5:
                self._blinks += 1
                for s, e in self._cur_min.items():
                    self._mins[s].append(e)
            self._cur_min = {}
        self.message = (f"Now blink fully {self.blinks_required} times — "
                        f"{min(self._blinks, self.blinks_required)} seen")
        if self._blinks >= self.blinks_required and not frame.in_event:
            return self._finish(now)
        if now - self._t0 >= self.blink_seconds:
            if self._blinks >= 2:
                return self._finish(now)
            return self._fail(
                f"Only {self._blinks} clear blink(s) detected. Blink fully and a little "
                "slower, and make sure your eyes are well lit.", blinks=self._blinks)

    def _finish(self, now: float) -> None:
        sides = {}
        for s in SIDES:
            base = self._baselines[s]
            mins = self._mins[s]
            if mins:
                closed = float(np.median(mins))
            else:
                closed = base * self.config.default_closed_ratio
            depth = 1 - closed / base
            if mins and depth < 0.45:
                return self._fail("Your eyes did not seem to close fully during the blinks. "
                                  "Blink fully, or check for reflections on glasses.", depth=depth)
            sides[s] = EyeCalibration(base, max(0.0, closed))
        import time as _time
        cal = BlinkCalibration(sides["left"], sides["right"], created_at=_time.time(),
                               blinks_seen=self._blinks)
        self.phase = "done"
        self.message = "Calibration complete"
        self.result = CalibrationResult(True, "Blink calibration complete.", cal,
                                        {"blinks": self._blinks})

    def _fail(self, message: str, **details) -> None:
        self.phase = "failed"
        self.message = message
        self.result = CalibrationResult(False, message, None, details)
