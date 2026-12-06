"""
features/presence_tracker.py
────────────────────────────
Decides whether the user is currently at the screen.

The user is *present* while a face has been detected within the last
``away_after_seconds``.  The grace period prevents short detection drop-outs
(turning the head, a hand in front of the face) from being counted as away.

Used so that time away from the screen is not counted as active screen time
and does not affect the blink rate or the 20-20-20 work timer.
"""

from __future__ import annotations

import time
from typing import Optional

from utils.config import PresenceConfig


class PresenceTracker:
    def __init__(self, config: Optional[PresenceConfig] = None):
        self.config = config or PresenceConfig()
        self._last_face_seen: Optional[float] = None

    def update(self, face_detected: bool, now: Optional[float] = None) -> bool:
        """Feed one observation; returns the current presence state."""
        now = time.monotonic() if now is None else now
        if face_detected:
            self._last_face_seen = now
        return self.is_present(now)

    def is_present(self, now: Optional[float] = None) -> bool:
        if self._last_face_seen is None:
            return False
        now = time.monotonic() if now is None else now
        return now - self._last_face_seen <= self.config.away_after_seconds

    def reset(self) -> None:
        self._last_face_seen = None
