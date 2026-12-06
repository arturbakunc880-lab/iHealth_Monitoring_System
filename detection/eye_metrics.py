"""
detection/eye_metrics.py
────────────────────────
Pure geometry for landmark-based eye measurements (no MediaPipe import, so
everything here is unit-testable with hand-made points).

Eye Aspect Ratio (Soukupová & Čech, 2016)
-----------------------------------------
    EAR = (‖p2 − p6‖ + ‖p3 − p5‖) / (2 · ‖p1 − p4‖)

p1/p4 are the eye corners, p2/p3 points on the upper lid and p6/p5 the points
below them on the lower lid.  We average **three** vertical pairs instead of
two (the MediaPipe mesh has a lid point exactly above the pupil), which makes
the value less sensitive to a single noisy landmark.  EAR is ~0.25–0.35 for an
open eye and drops towards ~0.05 when the lids meet; the exact numbers differ
between people, which is why the blink logic works with *personal* baselines.

Coordinates must be in **pixels** (x · width, y · height).  Using MediaPipe's
normalised coordinates directly would distort EAR on non-square frames.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Sequence

import numpy as np

# MediaPipe Face Mesh / Face Landmarker indices (478-point topology).
# "A" is the eye the model labels as the subject's right eye (image left in an
# un-mirrored frame); "B" is the other one.  Which one is the *user's* left eye
# is decided from the image position and the mirror flag (see assign_sides).
EYE_A = {
    "corners": (33, 133),
    "pairs": ((160, 144), (159, 145), (158, 153)),
    "contour": (33, 7, 163, 144, 145, 153, 154, 155, 133, 173, 157, 158, 159, 160, 161, 246),
}
EYE_B = {
    "corners": (263, 362),
    "pairs": ((387, 373), (386, 374), (385, 380)),
    "contour": (263, 249, 390, 373, 374, 380, 381, 382, 362, 398, 384, 385, 386, 387, 388, 466),
}
# Rigid points used to measure frame-to-frame tracking jitter.
STABLE_POINTS = (1, 4, 10, 152, 234, 454, 168)
FACE_LEFT_RIGHT = (234, 454)          # cheek edges → face width
FACE_TOP_BOTTOM = (10, 152)           # forehead top / chin


def _dist(a: Sequence[float], b: Sequence[float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def eye_aspect_ratio(points_px: np.ndarray, eye: dict) -> Optional[float]:
    """EAR for one eye from an (N, 2+) array of pixel landmarks."""
    c1, c2 = eye["corners"]
    horizontal = _dist(points_px[c1], points_px[c2])
    if horizontal < 1e-6:
        return None
    vertical = sum(_dist(points_px[a], points_px[b]) for a, b in eye["pairs"]) / len(eye["pairs"])
    return float(vertical / horizontal)


def eye_width(points_px: np.ndarray, eye: dict) -> float:
    c1, c2 = eye["corners"]
    return _dist(points_px[c1], points_px[c2])


def eye_contour(points_px: np.ndarray, eye: dict) -> tuple[tuple[int, int], ...]:
    return tuple((int(round(points_px[i][0])), int(round(points_px[i][1]))) for i in eye["contour"])


def head_pose_from_matrix(matrix: Optional[np.ndarray]) -> tuple[Optional[float], Optional[float], Optional[float]]:
    """(yaw, pitch, roll) in degrees from MediaPipe's 4×4 facial transformation matrix."""
    if matrix is None:
        return None, None, None
    m = np.asarray(matrix, dtype=float)
    if m.shape != (4, 4):
        return None, None, None
    r = m[:3, :3]
    # Remove scale from each column.
    norms = np.linalg.norm(r, axis=0)
    if np.any(norms < 1e-9):
        return None, None, None
    r = r / norms
    pitch = math.degrees(math.atan2(r[2, 1], r[2, 2]))
    yaw = math.degrees(math.asin(max(-1.0, min(1.0, -r[2, 0]))))
    roll = math.degrees(math.atan2(r[1, 0], r[0, 0]))
    return yaw, pitch, roll


@dataclass(frozen=True)
class QualityThresholds:
    """Limits used by :func:`assess_quality` (all user-configurable via BlinkConfig)."""
    min_face_width_px: float = 80.0
    min_eye_width_px: float = 14.0
    max_abs_yaw: float = 35.0
    max_abs_pitch: float = 38.0
    max_abs_roll: float = 35.0
    min_brightness: float = 20.0          # below: too dark to trust landmarks
    dim_brightness: float = 45.0          # below: still measured, but warn
    max_brightness: float = 225.0
    min_contrast: float = 14.0
    # Rigid-landmark movement per frame, as a fraction of face width.
    max_jitter: float = 0.12
    # An eye is unreliable if it is much narrower than the other (strong turn).
    min_eye_width_ratio: float = 0.62
    edge_margin_px: int = 4


@dataclass(frozen=True)
class QualityReport:
    score: float                       # 0..1
    issues: tuple[str, ...]            # user-facing reasons
    eye_a_ok: bool
    eye_b_ok: bool
    eye_a_issue: Optional[str]
    eye_b_issue: Optional[str]


def assess_quality(
    *,
    face_width_px: float,
    eye_a_width: float,
    eye_b_width: float,
    eye_a_contour: Sequence[tuple[int, int]],
    eye_b_contour: Sequence[tuple[int, int]],
    frame_w: int,
    frame_h: int,
    yaw: Optional[float],
    pitch: Optional[float],
    roll: Optional[float],
    brightness: Optional[float],
    contrast: Optional[float],
    jitter: Optional[float],
    t: QualityThresholds = QualityThresholds(),
) -> QualityReport:
    """Combine simple, explainable checks into a 0..1 quality score.

    MediaPipe's Python Face Landmarker does not return a per-face confidence,
    so "detection quality" here is our own transparent assessment.  Every
    reduction comes with a reason that the UI shows to the user.
    """
    score = 1.0
    issues: list[str] = []

    def penalise(factor: float, reason: str) -> None:
        nonlocal score
        score *= factor
        if reason not in issues:
            issues.append(reason)

    # Face size (distance to camera / resolution).
    if face_width_px < t.min_face_width_px:
        penalise(max(0.2, face_width_px / t.min_face_width_px) * 0.6, "Face too small — move closer")

    # Head pose.
    if yaw is not None and abs(yaw) > t.max_abs_yaw:
        penalise(0.35, "Head turned — face the screen")
    elif yaw is not None and abs(yaw) > t.max_abs_yaw * 0.7:
        penalise(0.85, "Head slightly turned")
    if pitch is not None and abs(pitch) > t.max_abs_pitch:
        penalise(0.4, "Head tilted up/down")
    if roll is not None and abs(roll) > t.max_abs_roll:
        penalise(0.6, "Head tilted sideways")

    # Lighting.
    if brightness is not None:
        if brightness < t.min_brightness:
            penalise(0.3, "Too dark — add front light")
        elif brightness < t.dim_brightness:
            penalise(0.85, "Dim lighting — add front light")
        elif brightness > t.max_brightness:
            penalise(0.5, "Overexposed — reduce backlight")
    if contrast is not None and contrast < t.min_contrast:
        penalise(0.6, "Low contrast lighting")

    # Tracking stability.
    if jitter is not None and jitter > t.max_jitter:
        penalise(0.4, "Fast movement — hold still")

    # Per-eye checks.
    def eye_check(width: float, other: float, contour) -> Optional[str]:
        if width < t.min_eye_width_px:
            return "eye too small"
        if other > 0 and width / other < t.min_eye_width_ratio:
            return "eye turned away"
        m = t.edge_margin_px
        for (x, y) in contour:
            if x < m or y < m or x > frame_w - m or y > frame_h - m:
                return "eye at frame edge"
        return None

    a_issue = eye_check(eye_a_width, eye_b_width, eye_a_contour)
    b_issue = eye_check(eye_b_width, eye_a_width, eye_b_contour)
    a_ok, b_ok = a_issue is None, b_issue is None
    if not a_ok and not b_ok:
        penalise(0.3, "Eyes not clearly visible")
    elif not a_ok or not b_ok:
        penalise(0.85, "Only one eye clearly visible")

    # A strongly turned or tilted head makes EAR unreliable for *both* eyes.
    pose_bad = ((yaw is not None and abs(yaw) > t.max_abs_yaw)
                or (pitch is not None and abs(pitch) > t.max_abs_pitch))
    if pose_bad:
        a_ok = b_ok = False
        a_issue = a_issue or "head pose"
        b_issue = b_issue or "head pose"
    if brightness is not None and brightness < t.min_brightness:
        a_ok = b_ok = False
        a_issue = a_issue or "too dark"
        b_issue = b_issue or "too dark"
    if jitter is not None and jitter > t.max_jitter:
        a_ok = b_ok = False
        a_issue = a_issue or "moving"
        b_issue = b_issue or "moving"

    return QualityReport(round(max(0.0, min(1.0, score)), 3), tuple(issues),
                         a_ok, b_ok, a_issue, b_issue)


def assign_sides(eye_a_center_x: float, eye_b_center_x: float, mirrored: bool) -> tuple[str, str]:
    """Return (side of eye A, side of eye B) from the *user's* point of view.

    In a mirrored preview the user's left eye appears on the left of the
    image (like a mirror); in an un-mirrored frame it appears on the right.
    """
    a_is_image_left = eye_a_center_x < eye_b_center_x
    if mirrored:
        return ("left", "right") if a_is_image_left else ("right", "left")
    return ("right", "left") if a_is_image_left else ("left", "right")
