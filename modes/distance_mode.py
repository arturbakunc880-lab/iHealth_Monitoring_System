"""
modes/distance_mode.py
──────────────────────
Distance *view* overlay: viewfinder brackets around the face, coloured by
the distance state (teal = comfortable, amber = getting close, red = too
close).  The distance value itself is displayed by the Kivy UI.

History: in S4 this class detected the face and computed the distance; since
S5 Phase 2 detection lives in ``detection/`` and the S4 distance formula in
``features/distance_estimator.py``.  Keyboard shortcut D still selects it.
"""

from __future__ import annotations

import numpy as np

from detection.base import DetectionResult
from modes.overlay_utils import AMBER, RED, TEAL, draw_corner_brackets, draw_soft_box

# S4 constants (defaults of DistanceConfig)
KNOWN_DISTANCE_CM = 60.0
KNOWN_WIDTH_PX = 200
TOO_CLOSE_CM = 40.0


class DistanceMode:
    name = "distance"
    label = "Distance"

    def draw(self, frame: np.ndarray, detection: DetectionResult | None, snap) -> np.ndarray:
        if detection is None or detection.face_box is None:
            return frame
        if snap.too_close:
            color = RED
        elif snap.distance_cm is not None and snap.distance_cm < 50:
            color = AMBER
        else:
            color = TEAL
        draw_soft_box(frame, detection.face_box, color, 0.07)
        draw_corner_brackets(frame, detection.face_box, color, thickness=2)
        return frame
