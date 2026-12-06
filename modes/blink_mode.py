"""
modes/blink_mode.py
───────────────────
Blink *view* overlay: subtle face brackets plus eye markers.  Eye rings are
teal when the eyes are detected open; on a confirmed blink they briefly fill
(violet).  Blink rate and totals are displayed by the Kivy UI.

History: S4's BlinkMode detected eyes and owned the BlinkCounter; since S5
Phase 2 counting lives in ``core/monitoring_session.py`` and runs
continuously.  Keyboard shortcut B still selects this view.
"""

from __future__ import annotations

import cv2
import numpy as np

from detection.base import DetectionResult
from modes.overlay_utils import AMBER, GREY, TEAL, VIOLET, draw_corner_brackets


class BlinkMode:
    name = "blink"
    label = "Blink"

    STATE_COLORS = {"open": TEAL, "partial": AMBER, "closed": VIOLET, "unavailable": GREY}

    def draw(self, frame: np.ndarray, detection: DetectionResult | None, snap) -> np.ndarray:
        if detection is None or detection.face_box is None:
            return frame
        draw_corner_brackets(frame, detection.face_box, GREY, thickness=1, frac=0.16)
        if detection.has_landmarks:
            # Phase 3: real eye outlines from landmarks, coloured by eye state.
            for eye, state in ((detection.left_eye, getattr(snap, "left_eye_state", "open")),
                               (detection.right_eye, getattr(snap, "right_eye_state", "open"))):
                if eye is None or not eye.contour:
                    continue
                color = VIOLET if snap.blink_flash else self.STATE_COLORS.get(state, GREY)
                pts = np.array(eye.contour, dtype=np.int32).reshape(-1, 1, 2)
                if snap.blink_flash or state == "closed":
                    overlay = frame.copy()
                    cv2.fillPoly(overlay, [pts], color, cv2.LINE_AA)
                    cv2.addWeighted(overlay, 0.35, frame, 0.65, 0, frame)
                cv2.polylines(frame, [pts], True, color, 2, cv2.LINE_AA)
            return frame
        color = VIOLET if snap.blink_flash else TEAL
        for (ex, ey, ew, eh) in detection.eye_boxes:
            center = (ex + ew // 2, ey + eh // 2)
            radius = max(6, int(min(ew, eh) * 0.42))
            if snap.blink_flash:
                overlay = frame.copy()
                cv2.circle(overlay, center, radius, color, -1, cv2.LINE_AA)
                cv2.addWeighted(overlay, 0.35, frame, 0.65, 0, frame)
            cv2.circle(frame, center, radius, color, 2, cv2.LINE_AA)
            cv2.circle(frame, center, 2, color, -1, cv2.LINE_AA)
        return frame
