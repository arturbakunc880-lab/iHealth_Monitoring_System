"""
modes/overlay_utils.py
──────────────────────
Shared OpenCV drawing helpers for the camera overlays.

S5 visual redesign: the video overlay only draws *geometry* (face corner
brackets, eye markers).  All numbers and text are shown by the Kivy UI with
the app's typography, so the preview looks clean and premium.
Colours match the UI design system (BGR order).
"""

from __future__ import annotations

import cv2
import numpy as np

FONT = cv2.FONT_HERSHEY_SIMPLEX

# Design-system colours in BGR
TEAL = (191, 212, 45)        # #2DD4BF
AMBER = (36, 191, 251)       # #FBBF24
RED = (113, 113, 248)        # #F87171
VIOLET = (250, 139, 167)     # #A78BFA
WHITE = (245, 237, 232)
GREY = (168, 146, 133)

# Legacy S4 names (kept for compatibility)
GREEN = (0, 200, 0)
CYAN = (255, 220, 0)
YELLOW = (0, 220, 255)
ORANGE = (0, 140, 255)


def put_text(img: np.ndarray, text: str, origin: tuple[int, int], color: tuple,
             scale: float = 0.7, thickness: int = 2) -> None:
    """Draw text with a dark shadow (S4 helper, still available)."""
    x, y = int(origin[0]), max(int(origin[1]), 15)
    cv2.putText(img, text, (x + 1, y + 1), FONT, scale, (0, 0, 0), thickness + 1, cv2.LINE_AA)
    cv2.putText(img, text, (x, y), FONT, scale, color, thickness, cv2.LINE_AA)


def draw_corner_brackets(img: np.ndarray, box, color, thickness: int = 2, frac: float = 0.22) -> None:
    """Minimal 'viewfinder' corners around a box instead of a full rectangle."""
    x, y, w, h = (int(v) for v in box)
    lx, ly = int(w * frac), int(h * frac)
    for (cx, cy, dx, dy) in ((x, y, 1, 1), (x + w, y, -1, 1), (x, y + h, 1, -1), (x + w, y + h, -1, -1)):
        cv2.line(img, (cx, cy), (cx + dx * lx, cy), color, thickness, cv2.LINE_AA)
        cv2.line(img, (cx, cy), (cx, cy + dy * ly), color, thickness, cv2.LINE_AA)


def draw_soft_box(img: np.ndarray, box, color, alpha: float = 0.08) -> None:
    """Very light tint inside the face box."""
    x, y, w, h = (int(v) for v in box)
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(img.shape[1], x + w), min(img.shape[0], y + h)
    if x1 <= x0 or y1 <= y0:
        return
    roi = img[y0:y1, x0:x1]
    tint = np.empty_like(roi)
    tint[:] = color
    cv2.addWeighted(tint, alpha, roi, 1 - alpha, 0, roi)
