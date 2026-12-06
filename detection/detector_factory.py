"""
detection/detector_factory.py
─────────────────────────────
Creates the best available face/eye detector.

Order (Phase 3):
1. **MediaPipe Face Landmarker** (landmarks, EAR, quality) — preferred.
2. **OpenCV Haar cascades** (S4 approach) — fallback when MediaPipe is not
   installed, the model file is missing/damaged, or it fails at runtime.

The returned detector is wrapped in :class:`ResilientDetector`, which restarts
MediaPipe after an internal error and switches to Haar permanently if errors
keep happening, so monitoring never stops because of the AI model.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np

from detection.base import DetectionResult, DetectorUnavailable, FaceEyeDetector

log = logging.getLogger("iHealth.detector")


@dataclass
class DetectorChoice:
    detector: Optional[FaceEyeDetector]
    name: str
    error: Optional[str] = None          # user-facing message if nothing works
    notice: Optional[str] = None         # user-facing message about a fallback


def _haar() -> FaceEyeDetector:
    from detection.haar_detector import HaarFaceEyeDetector
    return HaarFaceEyeDetector()


def _mediapipe() -> FaceEyeDetector:
    from detection.mediapipe_detector import MediaPipeFaceEyeDetector
    return MediaPipeFaceEyeDetector()


class ResilientDetector:
    """Primary detector with automatic restart and fallback."""

    MAX_ERRORS = 3            # errors within ERROR_WINDOW → switch to fallback
    ERROR_WINDOW = 60.0

    def __init__(self, primary: FaceEyeDetector,
                 fallback_factory: Optional[Callable[[], FaceEyeDetector]] = None):
        self._primary = primary
        self._active = primary
        self._fallback_factory = fallback_factory
        self._errors: list[float] = []
        self.notice: Optional[str] = None
        self.mirrored = True

    @property
    def name(self) -> str:
        return getattr(self._active, "name", "unknown")

    @property
    def zoomed(self) -> bool:
        return bool(getattr(self._active, "zoomed", False))

    def detect(self, frame_bgr: np.ndarray) -> DetectionResult:
        if hasattr(self._active, "mirrored"):
            self._active.mirrored = self.mirrored
        try:
            return self._active.detect(frame_bgr)
        except Exception as exc:
            log.exception("Detector %s failed", self.name)
            now = time.monotonic()
            self._errors = [t for t in self._errors if now - t < self.ERROR_WINDOW] + [now]
            if self._active is self._primary and len(self._errors) < self.MAX_ERRORS:
                try:
                    restart = getattr(self._primary, "restart", None)
                    if restart:
                        restart()
                except Exception:
                    log.exception("Detector restart failed")
            elif self._active is self._primary and self._fallback_factory is not None:
                try:
                    self._active = self._fallback_factory()
                    self.notice = (f"Advanced eye tracking stopped working ({exc}). "
                                   "Switched to basic detection; blink results are less precise.")
                    self.close_primary()
                except Exception:
                    log.exception("Fallback detector failed")
            h, w = frame_bgr.shape[:2]
            return DetectionResult(w, h, detector_name=self.name)

    def close_primary(self) -> None:
        close = getattr(self._primary, "close", None)
        if close:
            try:
                close()
            except Exception:
                pass

    def close(self) -> None:
        for det in {id(self._primary): self._primary, id(self._active): self._active}.values():
            close = getattr(det, "close", None)
            if close:
                try:
                    close()
                except Exception:
                    pass


def create_detector(prefer: str = "mediapipe") -> DetectorChoice:
    errors: list[str] = []
    notice: Optional[str] = None
    if prefer == "mediapipe":
        try:
            det = _mediapipe()
            return DetectorChoice(ResilientDetector(det, _haar), det.name)
        except DetectorUnavailable as exc:
            notice = str(exc)
            log.warning("MediaPipe unavailable: %s", exc)
        except Exception as exc:  # never crash the app because of the AI model
            notice = f"Advanced eye tracking could not start: {exc}"
            log.exception("MediaPipe failed to start")
    try:
        det = _haar()
        return DetectorChoice(ResilientDetector(det, None), det.name, notice=notice)
    except DetectorUnavailable as exc:
        errors.append(str(exc))
    except Exception as exc:
        errors.append(f"Haar detector failed to start: {exc}")
    if notice:
        errors.insert(0, notice)
    return DetectorChoice(None, "none", " ".join(errors))
