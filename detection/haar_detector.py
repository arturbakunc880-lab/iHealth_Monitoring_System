"""
detection/haar_detector.py
──────────────────────────
OpenCV Haar-cascade face + eye detector (the S4 detection approach,
refactored into one pass that serves both distance and blink monitoring).

S4 ran the face cascade separately in DistanceMode and BlinkMode and only
one of them per frame.  Here the face is detected once and the eyes are
searched inside it, producing a single :class:`DetectionResult`.

Improvements over S4 (Phase 2)
------------------------------
* CLAHE (local contrast equalisation) instead of global ``equalizeHist``:
  more robust to side lighting and backlight.
* Face detection runs on a frame downscaled to ≤640 px wide (faster), eye
  detection on the full-resolution face region (accurate).
* The eye search band excludes the forehead and nose (15–60 % of the face
  height) and eye sizes are bounded relative to the face size → fewer
  false eyes from eyebrows/nostrils.
* If the standard eye cascade finds nothing, the *eyeglasses* cascade bundled
  with OpenCV is tried before declaring the eyes closed.

Open/closed logic is unchanged from S4: "≥ 1 eye found" = OPEN.  Haar eye
cascades sometimes still fire on closed eyes, which is a known limitation;
Phase 3 replaces this with landmark-based Eye Aspect Ratio (MediaPipe) and
keeps this class as the fallback.
"""

from __future__ import annotations

import cv2
import numpy as np

from detection.base import Box, DetectionResult, DetectorUnavailable

_FACE = "haarcascade_frontalface_default.xml"
_EYE = "haarcascade_eye.xml"
_EYE_GLASSES = "haarcascade_eye_tree_eyeglasses.xml"


def _load_cascade(name: str):
    if not hasattr(cv2, "CascadeClassifier") or not hasattr(cv2, "data"):
        raise DetectorUnavailable(
            "This OpenCV version has no Haar cascade support (OpenCV 5 removed it). "
            "Install a 4.x version:  python -m pip install \"opencv-contrib-python>=4.8,<5\""
        )
    path = cv2.data.haarcascades + name
    cascade = cv2.CascadeClassifier(path)
    if cascade.empty():
        raise DetectorUnavailable(
            f"Could not load OpenCV cascade '{name}' from {path}. "
            "Reinstall OpenCV:  python -m pip install --force-reinstall \"opencv-contrib-python>=4.8,<5\""
        )
    return cascade


class HaarFaceEyeDetector:
    name = "haar"

    DETECT_WIDTH = 640

    def __init__(self, scale_factor: float = 1.1, min_neighbors_face: int = 5,
                 min_neighbors_eye: int = 8):
        self._face = _load_cascade(_FACE)
        self._eye = _load_cascade(_EYE)
        try:
            self._eye_glasses = _load_cascade(_EYE_GLASSES)
        except DetectorUnavailable:
            self._eye_glasses = None          # optional
        self._scale_factor = scale_factor
        self._min_neighbors_face = min_neighbors_face
        self._min_neighbors_eye = min_neighbors_eye
        self._clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))

    def detect(self, frame_bgr: np.ndarray) -> DetectionResult:
        h, w = frame_bgr.shape[:2]
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        gray = self._clahe.apply(gray)

        face = self._detect_face(gray, w)
        if face is None:
            return DetectionResult(w, h, detector_name=self.name)

        eyes = self._detect_eyes(gray, face)
        return DetectionResult(
            frame_width=w,
            frame_height=h,
            face_box=face,
            eye_boxes=tuple(eyes),
            eyes_open=len(eyes) > 0,
            detector_name=self.name,
        )

    # ──────────────────────────────────────────────────────────────────────

    def _detect_face(self, gray: np.ndarray, width: int) -> Box | None:
        scale = min(1.0, self.DETECT_WIDTH / float(width))
        small = gray if scale == 1.0 else cv2.resize(
            gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        # S4 used a 60-px minimum face on a ~640-px frame; scale it accordingly.
        min_side = max(30, int(60 * small.shape[1] / self.DETECT_WIDTH))
        faces = self._face.detectMultiScale(
            small, scaleFactor=self._scale_factor,
            minNeighbors=self._min_neighbors_face, minSize=(min_side, min_side),
        )
        if len(faces) == 0:
            return None
        x, y, fw, fh = max(faces, key=lambda r: r[2] * r[3])
        inv = 1.0 / scale
        return (int(x * inv), int(y * inv), int(fw * inv), int(fh * inv))

    def _detect_eyes(self, gray: np.ndarray, face: Box) -> list[Box]:
        x, y, fw, fh = face
        y1 = y + int(fh * 0.15)
        y2 = y + int(fh * 0.60)
        roi = gray[max(0, y1):max(0, y2), max(0, x):max(0, x + fw)]
        if roi.size == 0:
            return []
        min_eye = max(12, int(fw * 0.12))
        max_eye = max(min_eye + 1, int(fw * 0.45))
        kwargs = dict(scaleFactor=1.1, minNeighbors=self._min_neighbors_eye,
                      minSize=(min_eye, min_eye), maxSize=(max_eye, max_eye))
        eyes = self._eye.detectMultiScale(roi, **kwargs)
        if len(eyes) == 0 and self._eye_glasses is not None:
            eyes = self._eye_glasses.detectMultiScale(roi, **kwargs)
        # Keep at most the two largest candidates, mapped to frame coordinates.
        ranked = sorted((tuple(int(v) for v in e) for e in eyes),
                        key=lambda e: e[2] * e[3], reverse=True)[:2]
        return [(x + ex, y1 + ey, ew, eh) for (ex, ey, ew, eh) in ranked]
