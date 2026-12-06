"""
detection/base.py
─────────────────
Detector-independent data types.

Every detector (MediaPipe Face Landmarker, Haar fallback) returns a
:class:`DetectionResult`.  Business logic only depends on these dataclasses,
so it never needs to know which detector produced them and can be tested with
hand-made results instead of a webcam.

Phase 3 adds landmark measurements (:class:`EyeObservation`, head pose and a
detection-quality assessment).  All new fields are optional, so Haar results
and Phase-2 code keep working unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Protocol

import numpy as np

Box = tuple[int, int, int, int]          # x, y, w, h in frame pixels
Point = tuple[int, int]


class DetectorUnavailable(RuntimeError):
    """Raised when a detector cannot be initialised (missing model, bad install)."""


@dataclass(frozen=True)
class EyeObservation:
    """Landmark measurement of one eye in one frame.

    ``side`` is from the *user's* point of view ("left" = the user's left eye),
    independent of whether the preview is mirrored.
    """
    side: str
    ear: Optional[float]                 # Eye Aspect Ratio; None = not measurable
    reliable: bool                       # False → must not be used for blink decisions
    issue: Optional[str] = None          # why it is unreliable (user-facing, short)
    contour: tuple[Point, ...] = ()      # eye outline in frame pixels (overlay)
    width_px: float = 0.0                # corner-to-corner eye width in pixels
    blink_score: Optional[float] = None  # MediaPipe blendshape "eyeBlink" 0..1 (diagnostic)


@dataclass(frozen=True)
class DetectionResult:
    frame_width: int
    frame_height: int
    face_box: Optional[Box] = None
    eye_boxes: tuple[Box, ...] = field(default_factory=tuple)
    # True = open, False = closed, None = unknown (no face found).
    # Haar sets this directly; landmark detectors leave the decision to the
    # blink state machine and set it from EAR only as a rough hint.
    eyes_open: Optional[bool] = None
    detector_name: str = ""

    # ── Phase 3: landmark measurements (None for Haar) ──────────────────
    left_eye: Optional[EyeObservation] = None
    right_eye: Optional[EyeObservation] = None
    # 0..1 combined detection quality and the reasons it is reduced.
    quality: Optional[float] = None
    quality_issues: tuple[str, ...] = ()
    head_yaw: Optional[float] = None     # degrees, + = turned to the user's left
    head_pitch: Optional[float] = None   # degrees, + = looking up
    head_roll: Optional[float] = None    # degrees
    face_brightness: Optional[float] = None   # mean grey level of the face 0..255
    processing_ms: Optional[float] = None

    @property
    def face_detected(self) -> bool:
        return self.face_box is not None

    @property
    def face_width_px(self) -> Optional[int]:
        return None if self.face_box is None else int(self.face_box[2])

    @property
    def has_landmarks(self) -> bool:
        return self.left_eye is not None or self.right_eye is not None


class FaceEyeDetector(Protocol):
    name: str

    def detect(self, frame_bgr: np.ndarray) -> DetectionResult: ...
