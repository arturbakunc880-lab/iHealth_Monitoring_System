"""
features/blink_counter.py
─────────────────────────
Tracks individual blinks and computes a rolling Blinks-Per-Minute (BPM) value.

A blink is a full cycle  OPEN → CLOSED → OPEN  whose closed phase lasts
between ``min_close_duration`` (noise filter) and ``max_close_duration``
(longer closures are deliberate eye-closes, counted separately).

S5 changes (Phase 2)
--------------------
* **Fixed BPM formula (bug B1).**  S4 divided the number of blinks by the time
  since the *oldest blink*, so one blink 1.5 s ago produced 40 BPM.  BPM is
  now  ``blinks_in_window / observed_seconds_in_window × 60``  and is only
  reported once at least ``min_observation_seconds`` of observation exist.
* **Observed time instead of wall time.**  Time when the eyes were not being
  observed (no face, break, camera problem) is excluded from the window, so
  leaving the desk does not drag the rate down.
* A closure that spans an unobserved gap is discarded instead of being
  counted as a blink.
* Long closures and blink durations are recorded for later phases (fatigue).
* Every method accepts an optional ``now`` (monotonic seconds) so the logic
  can be unit-tested without real time or a webcam.

The S4 public API (``update``, ``get_bpm``, ``total_blinks``, ``reset``,
``MIN_CLOSE_DURATION``, ``MAX_CLOSE_DURATION``) is preserved.
"""

from __future__ import annotations

import time
from collections import deque
from typing import Optional

from utils.config import BlinkConfig


class BlinkCounter:
    """Counts eye blinks and exposes a rolling BPM metric."""

    def __init__(self, config: Optional[BlinkConfig] = None):
        self.config = config or BlinkConfig()

        self._blink_times: deque[float] = deque()
        # Observed time segments [start, end] (monotonic seconds)
        self._segments: deque[list[float]] = deque()
        self._segment_open = False

        self._eyes_were_open = True
        self._close_start_time: Optional[float] = None

        self.total_blinks = 0
        self.long_closures = 0
        self.last_blink_duration: Optional[float] = None

    # S4-compatible names; read from the (live-editable) config.
    @property
    def MIN_CLOSE_DURATION(self) -> float:  # noqa: N802
        return self.config.min_close_duration

    @property
    def MAX_CLOSE_DURATION(self) -> float:  # noqa: N802
        return self.config.max_close_duration

    # ──────────────────────────────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────────────────────────────

    def update(self, eyes_open: bool, now: Optional[float] = None) -> bool:
        """
        Feed the eye state observed in the current frame.

        Returns True if a new blink was confirmed in this call.
        """
        now = time.monotonic() if now is None else now
        blink_occurred = False

        self._extend_observation(now)

        if self._eyes_were_open and not eyes_open:
            # OPEN → CLOSED
            self._close_start_time = now

        elif not self._eyes_were_open and eyes_open:
            # CLOSED → OPEN
            if self._close_start_time is not None:
                duration = now - self._close_start_time
                if self.MIN_CLOSE_DURATION <= duration <= self.MAX_CLOSE_DURATION:
                    self._blink_times.append(now)
                    self.total_blinks += 1
                    self.last_blink_duration = duration
                    blink_occurred = True
                elif duration > self.MAX_CLOSE_DURATION:
                    self.long_closures += 1
            self._close_start_time = None

        self._eyes_were_open = eyes_open
        self._purge(now)
        return blink_occurred

    # ── Phase 3: events from the landmark blink state machine ───────────
    # With MediaPipe the open/closed decision is made by
    # features.blink_detector.BlinkDetector; this class then only keeps the
    # rolling BPM window, the observation time and the totals.

    def observe(self, now: Optional[float] = None) -> None:
        """This frame was a reliable observation of the eyes."""
        now = time.monotonic() if now is None else now
        self._extend_observation(now)
        self._purge(now)

    def record_blink(self, duration: float, now: Optional[float] = None) -> None:
        """A complete blink confirmed by the landmark state machine."""
        now = time.monotonic() if now is None else now
        self._blink_times.append(now)
        self.total_blinks += 1
        self.last_blink_duration = duration
        self._purge(now)

    def record_long_closure(self) -> None:
        self.long_closures += 1

    def mark_unobserved(self) -> None:
        """
        Tell the counter that the eyes are currently not observable
        (no face, break active, camera problem).  Any closure in progress is
        discarded and the next update starts a new observation segment.
        """
        self._segment_open = False
        self._eyes_were_open = True
        self._close_start_time = None

    def get_bpm(self, now: Optional[float] = None) -> float:
        """Rolling BPM; 0.0 while there is not enough observation yet (S4 API)."""
        bpm = self.get_bpm_or_none(now)
        return 0.0 if bpm is None else bpm

    def get_bpm_or_none(self, now: Optional[float] = None) -> Optional[float]:
        """Rolling BPM, or None if fewer than ``min_observation_seconds`` observed."""
        now = time.monotonic() if now is None else now
        self._purge(now)
        observed = self.observed_seconds_in_window(now)
        if observed < self.config.min_observation_seconds:
            return None
        return round(len(self._blink_times) / observed * 60.0, 1)

    def observed_seconds_in_window(self, now: Optional[float] = None) -> float:
        now = time.monotonic() if now is None else now
        cutoff = now - self.config.window_seconds
        total = 0.0
        for start, end in self._segments:
            total += max(0.0, end - max(start, cutoff))
        return total

    def blinks_in_window(self, now: Optional[float] = None) -> int:
        now = time.monotonic() if now is None else now
        self._purge(now)
        return len(self._blink_times)

    def reset(self) -> None:
        """Reset everything (call at the start of a new session)."""
        self._blink_times.clear()
        self._segments.clear()
        self._segment_open = False
        self._eyes_were_open = True
        self._close_start_time = None
        self.total_blinks = 0
        self.long_closures = 0
        self.last_blink_duration = None

    # ──────────────────────────────────────────────────────────────────────
    # Internals
    # ──────────────────────────────────────────────────────────────────────

    def _extend_observation(self, now: float) -> None:
        gap_ok = (
            self._segment_open
            and self._segments
            and now - self._segments[-1][1] <= self.config.max_update_gap
        )
        if gap_ok:
            self._segments[-1][1] = now
        else:
            # New segment: a closure cannot span an unobserved gap.
            self._eyes_were_open = True
            self._close_start_time = None
            self._segments.append([now, now])
            self._segment_open = True

    def _purge(self, now: float) -> None:
        cutoff = now - self.config.window_seconds
        while self._blink_times and self._blink_times[0] < cutoff:
            self._blink_times.popleft()
        while self._segments and self._segments[0][1] < cutoff:
            self._segments.popleft()
