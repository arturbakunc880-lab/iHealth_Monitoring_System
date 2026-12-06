"""
utils/camera_manager.py
───────────────────────
Opens, reads and releases the webcam with proper error handling.

Fixes / improvements over S4 (bugs B8, B10)
-------------------------------------------
* **Windows backends**: tries DirectShow first (opens in well under a second
  on most webcams), then Media Foundation, then OpenCV's default.  S4 used
  the default backend, which on Windows can take several seconds to open.
* **Status + message** instead of a console print, so the UI can show
  "Camera not found — check that no other app is using it".
* **Disconnect detection**: many consecutive failed reads mark the camera
  as lost; the worker then retries periodically.
* **Always released**: ``release()`` is idempotent and is called on shutdown.

This class is used only from the camera worker thread.
"""

from __future__ import annotations

import sys
from enum import Enum
from typing import Optional

import cv2
import numpy as np

from utils.config import CameraConfig


class CameraStatus(Enum):
    NOT_STARTED = "not_started"
    OPENING = "opening"
    RUNNING = "running"
    UNAVAILABLE = "unavailable"      # could not be opened
    LOST = "lost"                    # was running, then reads failed
    STOPPED = "stopped"


def _backend_candidates() -> list[tuple[int, str]]:
    if sys.platform.startswith("win"):
        return [(cv2.CAP_DSHOW, "DirectShow"), (cv2.CAP_MSMF, "Media Foundation"),
                (cv2.CAP_ANY, "default")]
    return [(cv2.CAP_ANY, "default")]


class CameraManager:
    def __init__(self, config: Optional[CameraConfig] = None):
        self.config = config or CameraConfig()
        self._cap: Optional[cv2.VideoCapture] = None
        self.status = CameraStatus.NOT_STARTED
        self.message = ""
        self.backend_name = ""
        self._failed_reads = 0

    @property
    def is_open(self) -> bool:
        return self._cap is not None and self._cap.isOpened()

    def open(self) -> bool:
        """Try each backend; returns True on success."""
        self.release()
        self.status = CameraStatus.OPENING
        idx = self.config.camera_index
        for backend, name in _backend_candidates():
            cap = None
            try:
                cap = cv2.VideoCapture(idx, backend)
                if cap is not None and cap.isOpened():
                    cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.config.frame_width)
                    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.config.frame_height)
                    ok, frame = cap.read()
                    if ok and frame is not None:
                        self._cap = cap
                        self.backend_name = name
                        self.status = CameraStatus.RUNNING
                        self.message = ""
                        self._failed_reads = 0
                        return True
            except cv2.error:
                pass
            if cap is not None:
                cap.release()
        self.status = CameraStatus.UNAVAILABLE
        self.message = (
            f"No camera found at index {idx}. Connect a webcam, close other apps that use it "
            "(Teams, Zoom, browser) and check Windows Settings › Privacy › Camera. "
            "Retrying automatically…"
        )
        return False

    def read(self) -> Optional[np.ndarray]:
        """Return a BGR frame, or None if this read failed."""
        if not self.is_open:
            return None
        try:
            ok, frame = self._cap.read()   # type: ignore[union-attr]
        except cv2.error:
            ok, frame = False, None
        if ok and frame is not None:
            self._failed_reads = 0
            return frame
        self._failed_reads += 1
        if self._failed_reads >= self.config.max_failed_reads:
            self.release()
            self.status = CameraStatus.LOST
            self.message = "The camera stopped sending images (disconnected?). Retrying…"
        return None

    def release(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except cv2.error:
                pass
            self._cap = None
        if self.status == CameraStatus.RUNNING:
            self.status = CameraStatus.STOPPED
