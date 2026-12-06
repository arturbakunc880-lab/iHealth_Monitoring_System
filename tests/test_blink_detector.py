"""
Tests for the landmark-based blink state machine and personal calibration
(features/blink_detector.py).  No camera or MediaPipe needed: detection
results are built by hand from EAR sequences at a fixed frame rate.
"""

from __future__ import annotations

import random

import pytest

from detection.base import DetectionResult, EyeObservation
from features.blink_detector import (
    BlinkCalibration, BlinkCalibrator, BlinkDetector, EyeCalibration,
)
from utils.config import BlinkConfig

FPS = 30.0
DT = 1.0 / FPS


def det(ear_l, ear_r=None, *, quality=1.0, rel_l=True, rel_r=True, yaw=0.0, pitch=0.0,
        face=True) -> DetectionResult | None:
    if not face:
        return DetectionResult(640, 480, detector_name="mediapipe")
    ear_r = ear_l if ear_r is None else ear_r
    left = None if ear_l is None else EyeObservation("left", ear_l, rel_l, None if rel_l else "test")
    right = None if ear_r is None else EyeObservation("right", ear_r, rel_r, None if rel_r else "test")
    return DetectionResult(640, 480, face_box=(200, 100, 200, 200), detector_name="mediapipe",
                           left_eye=left, right_eye=right, quality=quality,
                           head_yaw=yaw, head_pitch=pitch)


class Clip:
    """Feeds a sequence of frames to a detector and records events."""

    def __init__(self, detector: BlinkDetector | None = None):
        self.d = detector or BlinkDetector(BlinkConfig())
        self.t = 0.0
        self.events = []
        self.frames = []

    def feed(self, result, n: int = 1):
        for _ in range(n):
            f = self.d.update(result, self.t)
            self.frames.append(f)
            if f.event is not None:
                self.events.append(f.event)
            self.t += DT
        return self

    def open(self, seconds: float, ear: float = 0.30, **kw):
        return self.feed(det(ear, **kw), int(round(seconds * FPS)))

    def blink(self, open_ear=0.30, closed_ear=0.03, closed_frames=3, **kw):
        """Realistic profile: 3 closing frames, closed frames, 3 opening frames."""
        span = open_ear - closed_ear
        for frac in (0.7, 0.4, 0.15):
            self.feed(det(closed_ear + span * frac, **kw))
        self.feed(det(closed_ear, **kw), closed_frames)
        for frac in (0.25, 0.6, 0.9):
            self.feed(det(closed_ear + span * frac, **kw))
        return self

    def kinds(self):
        return [e.kind for e in self.events]

    @property
    def complete(self):
        return self.kinds().count("complete")


def warm(clip: Clip, ear=0.30) -> Clip:
    """Learning period (no calibration) so baselines exist."""
    return clip.open(3.0, ear)


# ─────────────────────────────────────────────────────────────────────────
# Core scenarios
# ─────────────────────────────────────────────────────────────────────────

def test_normal_complete_blink_counted_once_with_duration():
    c = warm(Clip()).blink().open(1.0)
    assert c.kinds() == ["complete"]
    e = c.events[0]
    assert 0.15 <= e.duration <= 0.45
    assert 0.05 <= e.closed_duration <= 0.25
    assert e.eyes == "both"


def test_learning_period_reports_status_and_never_counts():
    c = Clip().open(1.0).blink()
    assert c.frames[0].status == "learning"
    assert c.complete == 0


def test_partial_blink_is_not_a_complete_blink():
    c = warm(Clip()).blink(closed_ear=0.17).open(1.0)
    assert c.kinds() == ["partial"]
    assert c.d.partial_blinks == 1 and c.d.complete_blinks == 0


def test_long_closure_is_classified_separately():
    c = warm(Clip()).blink(closed_frames=int(1.2 * FPS)).open(1.0)
    assert c.kinds() == ["long_closure"]
    assert c.d.long_closures == 1 and c.complete == 0


def test_very_short_false_closure_is_rejected():
    c = warm(Clip())
    c.feed(det(0.03))              # one glitch frame
    c.open(1.0)
    assert c.complete == 0
    assert c.kinds() == ["rejected"]
    assert c.events[0].reason.startswith("too short")


def test_multiple_consecutive_blinks_each_counted():
    c = warm(Clip())
    for _ in range(6):
        c.blink().open(0.35)
    assert c.complete == 6


def test_rapid_blinks_without_full_reopening_each_counted():
    """Fast blinking: the eye only reopens to ~65-70 % between blinks."""
    c = warm(Clip())
    for _ in range(5):
        for ear in (0.20, 0.08, 0.03, 0.03, 0.12, 0.20, 0.22):   # peak openness ~0.70
            c.feed(det(ear))
    c.open(1.0)
    assert c.complete == 5


def test_rapid_back_to_back_full_blinks_each_counted():
    """Very fast blinking at ~4 per second with only a brief reopening."""
    c = warm(Clip())
    for _ in range(8):
        for ear in (0.15, 0.04, 0.03, 0.10, 0.21, 0.24):
            c.feed(det(ear))
    c.open(1.0)
    assert c.complete == 8


def test_flutter_inside_one_blink_is_not_double_counted():
    c = warm(Clip())
    for ear in (0.20, 0.08, 0.03, 0.03, 0.14, 0.18, 0.05, 0.03, 0.12, 0.25, 0.30):
        c.feed(det(ear))
    c.open(1.0)
    assert c.complete == 1


def test_temporary_landmark_loss_inside_blink_is_tolerated():
    c = warm(Clip())
    c.feed(det(0.20)).feed(det(0.08)).feed(det(0.03))
    c.feed(None, 2)                # 66 ms without landmarks
    c.feed(det(0.03)).feed(det(0.15)).feed(det(0.26)).feed(det(0.30))
    c.open(1.0)
    assert c.complete == 1


def test_long_landmark_loss_inside_blink_discards_it():
    c = warm(Clip())
    c.feed(det(0.20)).feed(det(0.05))
    c.feed(None, int(0.4 * FPS))   # 400 ms lost
    c.feed(det(0.30), 10)
    assert c.complete == 0
    assert any(e.reason == "tracking lost during blink" for e in c.events)


def test_landmark_loss_while_open_creates_nothing():
    c = warm(Clip()).feed(None, 20).open(1.0)
    assert c.events == []


def test_one_eye_undetectable_uses_the_other_eye():
    c = warm(Clip())
    c.blink(rel_r=False)
    assert c.frames[-1].message == "Tracking with left eye only"
    assert c.frames[-1].right.state == "unavailable"
    c.open(0.5)
    assert c.complete == 1
    assert c.events[0].eyes == "left"


def test_one_eye_missing_completely():
    """The right eye is not returned at all (e.g. out of frame)."""
    c2 = warm(Clip())
    for ear in (0.22, 0.12, 0.03, 0.03, 0.03, 0.12, 0.25, 0.30):
        r = det(ear)
        c2.feed(DetectionResult(640, 480, face_box=r.face_box, detector_name="mediapipe",
                                left_eye=r.left_eye, right_eye=None, quality=1.0))
    c2.open(0.5)
    assert c2.complete == 1


def test_no_face_detected_reports_status_and_no_blinks():
    c = Clip()
    c.feed(det(None, face=False), 60)
    assert c.events == []
    assert c.frames[-1].status == "no_face"
    assert c.frames[-1].observed is False


def test_low_quality_frames_never_produce_blinks():
    c = warm(Clip())
    c.blink(quality=0.3).open(1.0, quality=0.3)
    assert c.complete == 0
    assert c.frames[-1].status == "unreliable"


def test_unreliable_eyes_never_produce_blinks():
    c = warm(Clip())
    c.blink(rel_l=False, rel_r=False).open(1.0)
    assert c.complete == 0


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_noisy_ear_counts_exactly_the_real_blinks(seed):
    rng = random.Random(seed)
    c = Clip()

    def noisy(e):
        return max(0.0, e + rng.gauss(0, 0.015))
    for _ in range(int(3 * FPS)):
        c.feed(det(noisy(0.30), noisy(0.30)))
    for _ in range(10):
        for _ in range(int(rng.uniform(1.5, 4.0) * FPS)):
            c.feed(det(noisy(0.30), noisy(0.30)))
        for ear in (0.22, 0.12, 0.04, 0.03, 0.04, 0.12, 0.24):
            c.feed(det(noisy(ear), noisy(ear)))
    c.open(1.0)
    assert c.complete == 10
    assert c.kinds().count("rejected") == 0


@pytest.mark.parametrize("open_ear,closed_ear", [(0.20, 0.03), (0.30, 0.04), (0.40, 0.06)])
def test_different_eye_opening_baselines(open_ear, closed_ear):
    c = warm(Clip(), open_ear)
    for _ in range(4):
        c.blink(open_ear=open_ear, closed_ear=closed_ear).open(0.6, open_ear)
    # A shallow (partial) movement for this person is still not a blink.
    c.blink(open_ear=open_ear, closed_ear=open_ear * 0.6).open(0.6, open_ear)
    assert c.complete == 4
    assert c.kinds().count("partial") == 1


def test_fixed_threshold_would_fail_but_personal_baseline_works():
    """Narrow eyes (open EAR 0.19) sit below a classic fixed 0.21 threshold."""
    c = warm(Clip(), 0.19)
    c.open(5.0, 0.19)
    assert c.events == []          # a fixed threshold would see "closed" all the time
    c.blink(open_ear=0.19, closed_ear=0.03).open(0.5, 0.19)
    assert c.complete == 1


def test_gaze_down_slow_lid_lowering_is_not_a_blink_and_baseline_adapts():
    c = warm(Clip())
    steps = int(2.0 * FPS)
    for i in range(steps):
        c.feed(det(0.30 - 0.12 * i / steps))   # 0.30 → 0.18 over 2 s (reading)
    c.open(10.0, 0.18)
    assert c.complete == 0
    c.blink(open_ear=0.18, closed_ear=0.02).open(0.5, 0.18)
    assert c.complete == 1


def test_head_motion_shallow_dip_rejected_full_closure_kept():
    c = warm(Clip())
    # Nodding: EAR dips to ~0.5 openness while the head pitches 30°.
    for i, ear in enumerate((0.22, 0.17, 0.16, 0.17, 0.22, 0.29)):
        c.feed(det(ear, pitch=6.0 * i))
    c.open(0.6, pitch=30.0)
    assert c.complete == 0
    # Real blink during a moderate head turn is still counted.
    for i, ear in enumerate((0.20, 0.08, 0.03, 0.03, 0.03, 0.14, 0.26, 0.30)):
        c.feed(det(ear, yaw=3.0 * i))
    c.open(0.5, yaw=21.0)
    assert c.complete == 1


def test_wink_tracks_eyes_independently_and_is_not_a_full_blink():
    c = warm(Clip())
    seen_left_closed = False
    for ear in (0.20, 0.08, 0.03, 0.03, 0.03, 0.03, 0.12, 0.25, 0.30):
        c.feed(det(ear, 0.30))
        f = c.frames[-1]
        if f.left.state == "closed":
            seen_left_closed = True
            assert f.right.state == "open"
    c.open(0.5)
    assert seen_left_closed
    assert c.complete == 0


def test_refractory_prevents_immediate_retrigger():
    cfg = BlinkConfig()
    c = warm(Clip(BlinkDetector(cfg)))
    c.blink().feed(det(0.03))      # glitch right after reopening
    c.open(0.5)
    assert c.complete == 1


def test_eye_state_labels_follow_openness():
    cal = BlinkCalibration(EyeCalibration(0.30, 0.03), EyeCalibration(0.30, 0.03))
    d = BlinkDetector(BlinkConfig(), cal)
    assert d.update(det(0.30), 0.0).left.state == "open"
    assert d.update(det(0.17), 0.04).left.state == "partial"
    assert d.update(det(0.05), 0.08).left.state == "closed"


def test_calibration_removes_learning_period():
    cal = BlinkCalibration(EyeCalibration(0.30, 0.03), EyeCalibration(0.30, 0.03))
    c = Clip(BlinkDetector(BlinkConfig(), cal))
    c.open(0.2).blink().open(0.5)
    assert c.complete == 1


def test_calibration_roundtrip_dict():
    cal = BlinkCalibration(EyeCalibration(0.31, 0.04), EyeCalibration(0.29, 0.03), 123.0, "mediapipe", 3)
    again = BlinkCalibration.from_dict(cal.to_dict())
    assert again.left.baseline == pytest.approx(0.31) and again.right.closed == pytest.approx(0.03)
    assert again.blinks_seen == 3


# ─────────────────────────────────────────────────────────────────────────
# Personal calibration
# ─────────────────────────────────────────────────────────────────────────

def run_calibration(cal: BlinkCalibrator, frames):
    t = 0.0
    cal.start(t)
    for r in frames:
        cal.update(r, t)
        t += DT
        if not cal.active:
            break
    return cal


def calib_frames(open_ear=0.28, closed_ear=0.03, blinks=3, face_share=1.0, seed=0):
    rng = random.Random(seed)
    out = []
    for _ in range(int(4.2 * FPS)):
        out.append(det(open_ear + rng.gauss(0, 0.005)) if rng.random() < face_share
                   else det(None, face=False))
    for _ in range(blinks):
        out += [det(open_ear)] * 20
        span = open_ear - closed_ear
        out += [det(closed_ear + span * f) for f in (0.7, 0.35, 0.0, 0.0, 0.0, 0.3, 0.7, 1.0)]
    out += [det(open_ear)] * int(8 * FPS)
    return out


def test_calibration_succeeds_and_learns_personal_levels():
    cal = run_calibration(BlinkCalibrator(BlinkConfig()), calib_frames(0.24, 0.025))
    assert cal.phase == "done", cal.message
    res = cal.result.calibration
    assert res.left.baseline == pytest.approx(0.24, abs=0.01)
    assert res.left.closed == pytest.approx(0.025, abs=0.01)
    assert res.blinks_seen == 3


def test_calibration_fails_when_face_not_tracked():
    cal = run_calibration(BlinkCalibrator(BlinkConfig()), calib_frames(face_share=0.5))
    assert cal.phase == "failed"
    assert "tracked reliably" in cal.message


def test_calibration_fails_without_blinks():
    cal = run_calibration(BlinkCalibrator(BlinkConfig()), calib_frames(blinks=0))
    assert cal.phase == "failed"
    assert "clear blink" in cal.message


def test_calibration_fails_on_unstable_measurements():
    rng = random.Random(3)
    frames = [det(rng.uniform(0.15, 0.40)) for _ in range(int(4.5 * FPS))]
    cal = run_calibration(BlinkCalibrator(BlinkConfig()), frames)
    assert cal.phase == "failed"
    assert "unstable" in cal.message


def test_recalibration_can_be_started_again():
    c = BlinkCalibrator(BlinkConfig())
    run_calibration(c, calib_frames(blinks=0))
    assert c.phase == "failed"
    run_calibration(c, calib_frames())
    assert c.phase == "done"
