"""
modes/break_overlay.py
──────────────────────
20-20-20 break overlay drawn on the camera frame (moved unchanged in look
from S4 ``camera_app.draw_break_overlay``; the countdown total is now passed
in instead of importing BreakReminder inside the function).
"""

from __future__ import annotations

import cv2
import numpy as np

from modes.overlay_utils import FONT


def draw_break_overlay(frame: np.ndarray, seconds_remaining: int, total_seconds: float) -> np.ndarray:
    overlay = frame.copy()
    h, w = frame.shape[:2]

    banner_top, banner_bottom = int(h * 0.20), int(h * 0.80)
    cv2.rectangle(overlay, (0, banner_top), (w, banner_bottom), (10, 10, 30), -1)
    cv2.addWeighted(overlay, 0.75, frame, 0.25, 0, overlay)

    cx = w // 2
    lines = [
        ("20-20-20 EYE BREAK", 1.1, (0, 200, 200), 2),
        ("Look at something 20 feet (6 m) away", 0.6, (220, 220, 220), 1),
        ("for 20 seconds", 0.6, (220, 220, 220), 1),
    ]
    y = banner_top + 50
    for text, scale, color, thickness in lines:
        (tw, th), _ = cv2.getTextSize(text, FONT, scale, thickness)
        cv2.putText(overlay, text, (cx - tw // 2, y), FONT, scale, (0, 0, 0), thickness + 2, cv2.LINE_AA)
        cv2.putText(overlay, text, (cx - tw // 2, y), FONT, scale, color, thickness, cv2.LINE_AA)
        y += th + 16

    ring_cx, ring_cy, ring_r = cx, banner_bottom - 75, 50
    cv2.circle(overlay, (ring_cx, ring_cy), ring_r, (50, 50, 70), 8)
    total = max(1.0, float(total_seconds))
    angle = int(360 * max(0, seconds_remaining) / total)
    cv2.ellipse(overlay, (ring_cx, ring_cy), (ring_r, ring_r), -90, 0, angle,
                (0, 200, 200), 8, cv2.LINE_AA)
    num = str(seconds_remaining)
    (nw, nh), _ = cv2.getTextSize(num, FONT, 1.3, 3)
    cv2.putText(overlay, num, (ring_cx - nw // 2, ring_cy + nh // 2), FONT, 1.3,
                (255, 255, 255), 3, cv2.LINE_AA)

    hint = "Press [S] or 'Skip Break' to skip"
    (hw, _), _ = cv2.getTextSize(hint, FONT, 0.5, 1)
    cv2.putText(overlay, hint, (cx - hw // 2, banner_bottom - 8), FONT, 0.5,
                (150, 150, 170), 1, cv2.LINE_AA)
    return overlay
