"""
features/break_reminder.py
──────────────────────────
Implements the 20-20-20 eye-health rule:

  Every 20 minutes of screen time → look at something 20 feet (≈6 m) away
  for 20 seconds.

The reminder is a pure state machine polled by the monitoring loop.

States
------
WORKING   → the user is working; active (present) time accumulates
REMINDING → break is active; 20-second countdown is running and detection
            is paused.  Ends as *completed* (countdown finished) or
            *skipped* (user pressed Skip / S).

S5 changes (Phase 2)
--------------------
* Every break now produces a :class:`BreakEvent` (``started``, ``completed``
  or ``skipped``) so breaks can be counted and stored (bug B3).
* Work time accumulates only while the user is present.  Being away for at
  least ``natural_break_reset_seconds`` restarts the 20-minute timer.
* The countdown rounds *up* (S4 showed 19 immediately and hit 0 early).
* The unused ``PAUSED`` state was removed; ``is_paused()`` is kept.
* Optional ``now`` arguments make the timing fully unit-testable.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from enum import Enum, auto
from typing import Optional

from utils.config import BreakConfig


class ReminderState(Enum):
    WORKING = auto()
    REMINDING = auto()


@dataclass(frozen=True)
class BreakEvent:
    kind: str                     # "started" | "completed" | "skipped"
    started_at: float             # monotonic seconds
    ended_at: Optional[float]     # monotonic seconds (None for "started")

    @property
    def duration(self) -> float:
        return 0.0 if self.ended_at is None else self.ended_at - self.started_at


class BreakReminder:
    """20-20-20 break reminder controller."""

    def __init__(self, config: Optional[BreakConfig] = None, now: Optional[float] = None):
        self.config = config or BreakConfig()
        # S4-compatible class-style attributes
        self.WORK_INTERVAL_SECONDS = self.config.work_interval_seconds
        self.BREAK_DURATION_SECONDS = self.config.break_duration_seconds
        self.natural_resets = 0
        self.reset(now)

    # ──────────────────────────────────────────────────────────────────────
    # Lifecycle
    # ──────────────────────────────────────────────────────────────────────

    def reset(self, now: Optional[float] = None) -> None:
        """Restart the work timer (start of a new session)."""
        now = self._now(now)
        self._state = ReminderState.WORKING
        self._work_accum = 0.0
        self._last_tick = now
        self._break_start: Optional[float] = None
        self._present = True
        self._away_since: Optional[float] = None

    # ──────────────────────────────────────────────────────────────────────
    # Inputs
    # ──────────────────────────────────────────────────────────────────────

    def set_user_present(self, present: bool, now: Optional[float] = None) -> None:
        """Inform the reminder whether the user is currently at the screen."""
        now = self._now(now)
        self._advance(now)
        if present == self._present:
            return
        self._present = present
        self._away_since = None if present else now

    def tick(self, now: Optional[float] = None) -> Optional[BreakEvent]:
        """Advance the state machine; returns a BreakEvent when one occurs."""
        now = self._now(now)
        self._advance(now)

        if self._state == ReminderState.WORKING:
            if (
                not self._present
                and self._away_since is not None
                and now - self._away_since >= self.config.natural_break_reset_seconds
                and self._work_accum > 0
            ):
                # The user rested away from the screen → restart the timer.
                self._work_accum = 0.0
                self.natural_resets += 1

            if self._work_accum >= self.config.work_interval_seconds:
                self._state = ReminderState.REMINDING
                self._break_start = now
                self._work_accum = 0.0
                return BreakEvent("started", now, None)

        elif self._state == ReminderState.REMINDING:
            assert self._break_start is not None
            if now - self._break_start >= self.config.break_duration_seconds:
                return self._end_break(now, "completed")
        return None

    def start_break_now(self, now: Optional[float] = None) -> Optional[BreakEvent]:
        """Start a 20-20-20 break immediately (user-initiated)."""
        now = self._now(now)
        self._advance(now)
        if self._state != ReminderState.WORKING:
            return None
        self._state = ReminderState.REMINDING
        self._break_start = now
        self._work_accum = 0.0
        return BreakEvent("started", now, None)

    def skip_break(self, now: Optional[float] = None) -> Optional[BreakEvent]:
        """End an active break early (Skip button / S key)."""
        now = self._now(now)
        if self._state != ReminderState.REMINDING:
            return None
        return self._end_break(now, "skipped")

    # ──────────────────────────────────────────────────────────────────────
    # Queries
    # ──────────────────────────────────────────────────────────────────────

    def should_show_break(self) -> bool:
        return self._state == ReminderState.REMINDING

    def is_paused(self) -> bool:
        """True while detection should be skipped (break active)."""
        return self._state == ReminderState.REMINDING

    def break_countdown_remaining(self, now: Optional[float] = None) -> int:
        if self._break_start is None:
            return 0
        elapsed = self._now(now) - self._break_start
        return max(0, math.ceil(self.config.break_duration_seconds - elapsed))

    def time_until_next_break(self, now: Optional[float] = None) -> int:
        if self._state != ReminderState.WORKING:
            return 0
        remaining = self.config.work_interval_seconds - self.total_work_elapsed(now)
        return max(0, math.ceil(remaining))

    def total_work_elapsed(self, now: Optional[float] = None) -> float:
        """Active work seconds since the last break / reset."""
        now = self._now(now)
        extra = 0.0
        if self._state == ReminderState.WORKING and self._present:
            extra = max(0.0, now - self._last_tick)
        return self._work_accum + extra

    def get_state(self) -> ReminderState:
        return self._state

    # ──────────────────────────────────────────────────────────────────────
    # Internals
    # ──────────────────────────────────────────────────────────────────────

    @staticmethod
    def _now(now: Optional[float]) -> float:
        return time.monotonic() if now is None else now

    def _advance(self, now: float) -> None:
        dt = max(0.0, now - self._last_tick)
        self._last_tick = now
        if self._state == ReminderState.WORKING and self._present:
            self._work_accum += dt

    def _end_break(self, now: float, kind: str) -> BreakEvent:
        assert self._break_start is not None
        event = BreakEvent(kind, self._break_start, now)
        self._state = ReminderState.WORKING
        self._break_start = None
        self._work_accum = 0.0
        self._last_tick = now
        return event
