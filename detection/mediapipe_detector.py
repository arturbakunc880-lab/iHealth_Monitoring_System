"""
detection/mediapipe_detector.py
───────────────────────────────
Landmark-based face/eye detector using the **MediaPipe Tasks API**
(``mediapipe.tasks.python.vision.FaceLandmarker``, VIDEO running mode).

Per frame it produces:

* the user's left and right eye as :class:`EyeObservation` (EAR, outline,
  width, reliability + reason),
* head pose (yaw / pitch / roll) from the facial transformation matrix,
* face brightness / contrast and frame-to-frame tracking jitter,
* a transparent 0..1 detection-quality score with user-facing reasons,
* a *Haar-equivalent* face box so the distance estimator and existing
  calibrations keep working when the detector changes.

It never decides "blink" itself — that is the job of
:mod:`features.blink_detector`, which also applies the personal thresholds.

The model file (``face_landmarker.task``, Apache-2.0, by Google) is looked up
in ``assets/models``.  If it is missing or damaged, :class:`DetectorUnavailable`
is raised and the factory falls back to the Haar detector.
"""

from __future__ import annotations

import hashlib
import logging
import os
import time
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from detection.base import DetectionResult, DetectorUnavailable, EyeObservation
from detection.eye_metrics import (
    EYE_A, EYE_B, FACE_LEFT_RIGHT, FACE_TOP_BOTTOM, STABLE_POINTS, QualityThresholds,
    assess_quality, assign_sides, eye_aspect_ratio, eye_contour, eye_width,
    head_pose_from_matrix,
)

log = logging.getLogger("iHealth.mediapipe")

MODEL_FILENAME = "face_landmarker.task"
# SHA-256 of Google's official float16/1 face_landmarker.task.
MODEL_SHA256 = "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/face_landmarker/"
             "face_landmarker/float16/1/face_landmarker.task")

# Ratio between the OpenCV Haar face-box width and the landmark cheek-to-cheek
# width (234 ↔ 454), measured on real videos (tools/evaluate_video.py
# --compare-haar).  Keeps distance estimates/calibrations consistent across
# detectors.
HAAR_EQUIVALENT_SCALE = 1.31


def default_model_path() -> Path:
    env = os.environ.get("IHEALTH_FACE_MODEL")
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent / "assets" / "models" / MODEL_FILENAME


def verify_model(path: Path) -> Optional[str]:
    """Return an error message if the model file is missing or not the expected file."""
    if not path.is_file():
        return (f"MediaPipe model not found at {path}. Run  python tools\\download_model.py  "
                "(needs internet once) — using basic (Haar) detection meanwhile.")
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != MODEL_SHA256:
        return (f"MediaPipe model at {path} is damaged or not the expected version. "
                "Run  python tools\\download_model.py  to replace it.")
    return None


class MediaPipeFaceEyeDetector:
    name = "mediapipe"

    # Frames are downscaled to at most this width before inference (speed);
    # landmarks are normalised, so results are mapped back to full resolution.
    INFER_WIDTH = 960
    # Far-away faces: if the face is narrower than this share of the frame,
    # the next frame is processed as a zoomed crop around it (MediaPipe's
    # short-range face model loses faces that are only a few % of the image).
    ZOOM_BELOW_FACE_FRACTION = 0.20
    ZOOM_CROP_FACE_MULTIPLE = 3.2
    ZOOM_MIN_CROP = 200

    def __init__(self, model_path: Optional[Path] = None,
                 thresholds: QualityThresholds = QualityThresholds(),
                 min_detection_confidence: float = 0.5,
                 min_presence_confidence: float = 0.5,
                 min_tracking_confidence: float = 0.5,
                 output_blendshapes: bool = True,
                 verify: bool = True):
        try:
            import mediapipe as mp
            from mediapipe.tasks.python import BaseOptions
            from mediapipe.tasks.python import vision
        except Exception as exc:          # ImportError, DLL load failure on Windows …
            raise DetectorUnavailable(
                f"MediaPipe is not available ({exc}). Install it with  "
                "python -m pip install -r requirements.txt") from exc

        self._mp = mp
        self._vision = vision
        self.model_path = Path(model_path) if model_path else default_model_path()
        if verify:
            problem = verify_model(self.model_path)
            if problem:
                raise DetectorUnavailable(problem)
        self._options = vision.FaceLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=str(self.model_path)),
            running_mode=vision.RunningMode.VIDEO,
            num_faces=1,
            min_face_detection_confidence=min_detection_confidence,
            min_face_presence_confidence=min_presence_confidence,
            min_tracking_confidence=min_tracking_confidence,
            output_face_blendshapes=output_blendshapes,
            output_facial_transformation_matrixes=True,
        )
        self.thresholds = thresholds
        self.mirrored = True             # set by the camera worker
        self._landmarker = None
        self._last_ts_ms = -1
        self._prev_stable: Optional[np.ndarray] = None
        self._prev_face_w: Optional[float] = None
        self.restarts = 0
        self._roi: Optional[tuple[int, int, int]] = None    # (cx, cy, side) in frame px
        self._misses = 0
        self._haar = None                                    # lazy, used to re-find small faces
        self.zoomed = False
        self._create()

    # ──────────────────────────────────────────────────────────────────────

    def _create(self) -> None:
        try:
            self._landmarker = self._vision.FaceLandmarker.create_from_options(self._options)
        except Exception as exc:
            raise DetectorUnavailable(f"MediaPipe Face Landmarker could not start: {exc}") from exc
        self._last_ts_ms = -1
        self._prev_stable = None

    def restart(self) -> None:
        """Recreate the landmarker (used after an internal error)."""
        self.close()
        self.restarts += 1
        self._create()

    def close(self) -> None:
        if getattr(self, "_landmarker", None) is not None:
            try:
                self._landmarker.close()
            except Exception:
                pass
            self._landmarker = None

    def __del__(self):  # pragma: no cover - best effort
        self.close()

    # ──────────────────────────────────────────────────────────────────────

    def detect(self, frame_bgr: np.ndarray, timestamp_ms: Optional[int] = None) -> DetectionResult:
        t0 = time.perf_counter()
        h, w = frame_bgr.shape[:2]
        if self._landmarker is None:
            self._create()

        ts = int(time.monotonic() * 1000) if timestamp_ms is None else int(timestamp_ms)
        region = self._region(frame_bgr)
        result, (rx, ry, rw, rh) = self._infer(frame_bgr, region, ts)
        if not result.face_landmarks and region is not None:
            # Zoomed crop lost the face → try the whole frame in the same call.
            result, (rx, ry, rw, rh) = self._infer(frame_bgr, None, ts + 1)
        self.zoomed = bool(result.face_landmarks) and (rw, rh) != (w, h)

        if not result.face_landmarks:
            self._prev_stable = None
            self._roi = None
            self._misses += 1
            if self._misses >= 3:
                self._roi = self._haar_roi(frame_bgr)   # far face? zoom next frame
            return DetectionResult(w, h, detector_name=self.name,
                                   processing_ms=(time.perf_counter() - t0) * 1000)
        self._misses = 0

        lms = result.face_landmarks[0]
        pts = np.array([(rx + lm.x * rw, ry + lm.y * rh) for lm in lms], dtype=np.float64)
        self._update_roi(pts, w, h)

        blink_scores = {}
        if getattr(result, "face_blendshapes", None):
            for cat in result.face_blendshapes[0]:
                if cat.category_name in ("eyeBlinkLeft", "eyeBlinkRight"):
                    blink_scores[cat.category_name] = float(cat.score)
        matrix = None
        if getattr(result, "facial_transformation_matrixes", None):
            matrix = np.asarray(result.facial_transformation_matrixes[0])
        yaw, pitch, roll = head_pose_from_matrix(matrix)

        return self._build_result(pts, w, h, frame_bgr, yaw, pitch, roll, blink_scores,
                                  (time.perf_counter() - t0) * 1000)

    # ──────────────────────────────────────────────────────────────────────
    # Inference helpers (zoom for far faces)
    # ──────────────────────────────────────────────────────────────────────

    def _region(self, frame) -> Optional[tuple[int, int, int, int]]:
        if self._roi is None:
            return None
        h, w = frame.shape[:2]
        cx, cy, side = self._roi
        side = int(min(side, w, h))
        x0 = int(min(max(0, cx - side // 2), w - side))
        y0 = int(min(max(0, cy - side // 2), h - side))
        return (x0, y0, side, side)

    def _infer(self, frame, region, ts: int):
        h, w = frame.shape[:2]
        if region is None:
            x0, y0, rw, rh = 0, 0, w, h
            crop = frame
        else:
            x0, y0, rw, rh = region
            crop = frame[y0:y0 + rh, x0:x0 + rw]
        scale = min(1.0, self.INFER_WIDTH / float(rw))
        if scale < 1.0:
            crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        elif region is not None and rw < 256:
            crop = cv2.resize(crop, (256, 256), interpolation=cv2.INTER_LINEAR)
        rgb = np.ascontiguousarray(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB))
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)
        # VIDEO mode requires strictly increasing timestamps.
        if ts <= self._last_ts_ms:
            ts = self._last_ts_ms + 1
        self._last_ts_ms = ts
        return self._landmarker.detect_for_video(image, ts), (x0, y0, rw, rh)

    def _update_roi(self, pts: np.ndarray, w: int, h: int) -> None:
        l, r = FACE_LEFT_RIGHT
        face_w = float(np.hypot(*(pts[r] - pts[l])))
        # Hysteresis: start zooming below 20 % of the frame width, stop above 25 %,
        # so a face near the limit does not flip between modes every frame.
        limit = self.ZOOM_BELOW_FACE_FRACTION * (1.25 if self._roi is not None else 1.0)
        if face_w < limit * w:
            cx = int((pts[l][0] + pts[r][0]) / 2)
            cy = int(np.mean(pts[:, 1]))
            side = int(max(self.ZOOM_MIN_CROP, face_w * self.ZOOM_CROP_FACE_MULTIPLE))
            self._roi = (cx, cy, side)
        else:
            self._roi = None

    def _haar_roi(self, frame) -> Optional[tuple[int, int, int]]:
        """Find a (possibly small) face with the Haar cascade to aim the zoom."""
        try:
            if self._haar is None:
                from detection.haar_detector import HaarFaceEyeDetector
                self._haar = HaarFaceEyeDetector()
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            box = self._haar._detect_face(self._haar._clahe.apply(gray), frame.shape[1])
        except Exception:
            return None
        if box is None:
            return None
        x, y, bw, bh = box
        side = int(max(self.ZOOM_MIN_CROP, bw / HAAR_EQUIVALENT_SCALE * self.ZOOM_CROP_FACE_MULTIPLE))
        return (x + bw // 2, y + bh // 2, side)

    # ──────────────────────────────────────────────────────────────────────

    def _build_result(self, pts, w, h, frame_bgr, yaw, pitch, roll, blink_scores, ms) -> DetectionResult:
        # Face geometry.
        l, r = FACE_LEFT_RIGHT
        top, chin = FACE_TOP_BOTTOM
        face_w = float(np.hypot(*(pts[r] - pts[l])))
        cx = float((pts[l][0] + pts[r][0]) / 2)
        cy = float((pts[top][1] + pts[chin][1]) / 2)
        box_w = face_w * HAAR_EQUIVALENT_SCALE
        face_box = (int(cx - box_w / 2), int(cy - box_w / 2), int(box_w), int(box_w))

        # Lighting inside the face (cheek-to-cheek, forehead-to-chin).
        x0, x1 = int(max(0, min(pts[l][0], pts[r][0]))), int(min(w, max(pts[l][0], pts[r][0])))
        y0, y1 = int(max(0, pts[top][1])), int(min(h, pts[chin][1]))
        brightness = contrast = None
        if x1 - x0 > 8 and y1 - y0 > 8:
            roi = cv2.cvtColor(frame_bgr[y0:y1:2, x0:x1:2], cv2.COLOR_BGR2GRAY)
            brightness, contrast = float(roi.mean()), float(roi.std())

        # Tracking jitter: rigid-point movement relative to face width.
        stable = pts[list(STABLE_POINTS)]
        jitter = None
        if self._prev_stable is not None and face_w > 1:
            jitter = float(np.median(np.linalg.norm(stable - self._prev_stable, axis=1)) / face_w)
        self._prev_stable = stable

        ear_a, ear_b = eye_aspect_ratio(pts, EYE_A), eye_aspect_ratio(pts, EYE_B)
        wa, wb = eye_width(pts, EYE_A), eye_width(pts, EYE_B)
        ca, cb = eye_contour(pts, EYE_A), eye_contour(pts, EYE_B)
        q = assess_quality(face_width_px=face_w, eye_a_width=wa, eye_b_width=wb,
                           eye_a_contour=ca, eye_b_contour=cb, frame_w=w, frame_h=h,
                           yaw=yaw, pitch=pitch, roll=roll, brightness=brightness,
                           contrast=contrast, jitter=jitter, t=self.thresholds)

        side_a, side_b = assign_sides(float(np.mean([p[0] for p in ca])),
                                      float(np.mean([p[0] for p in cb])), self.mirrored)

        # MediaPipe's blendshape names refer to the subject's eyes in an
        # un-mirrored image; map them to *user* sides.
        def score_for(side: str) -> Optional[float]:
            key = "eyeBlinkLeft" if side == "left" else "eyeBlinkRight"
            return blink_scores.get(key)

        eye_a = EyeObservation(side_a, ear_a, q.eye_a_ok and ear_a is not None, q.eye_a_issue,
                               ca, wa, score_for(side_a) if not self.mirrored else score_for(side_b))
        eye_b = EyeObservation(side_b, ear_b, q.eye_b_ok and ear_b is not None, q.eye_b_issue,
                               cb, wb, score_for(side_b) if not self.mirrored else score_for(side_a))
        left, right = (eye_a, eye_b) if side_a == "left" else (eye_b, eye_a)

        def box(contour):
            xs = [p[0] for p in contour]
            ys = [p[1] for p in contour]
            return (min(xs), min(ys), max(1, max(xs) - min(xs)), max(1, max(ys) - min(ys)))

        return DetectionResult(
            frame_width=w, frame_height=h, face_box=face_box,
            eye_boxes=(box(left.contour), box(right.contour)),
            eyes_open=None, detector_name=self.name,
            left_eye=left, right_eye=right,
            quality=q.score, quality_issues=q.issues,
            head_yaw=yaw, head_pitch=pitch, head_roll=roll,
            face_brightness=brightness, processing_ms=ms,
        )
