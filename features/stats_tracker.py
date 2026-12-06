"""
features/stats_tracker.py
─────────────────────────
Collects and aggregates statistics for one monitoring session.

S5 changes (Phase 2)
--------------------
* **Bug B2** — ``total_blinks`` is the real number of confirmed blinks
  (S4 saved the number of BPM samples, capped at 300).
* **Bug B3** — completed and skipped breaks are counted.
* **Bug B5** — averages cover the *whole session* (running sum / count over
  1-Hz samples).  S4 kept the last 300 per-frame samples (~10 s).
* **Bug B7** — BPM samples are only taken while the user is present and a
  valid BPM exists, so no-face periods no longer drag the average to 0.
* **Presence** — elapsed time is split into *active* (user at the screen),
  *away* (no face / not monitored) and *break* time.  "Screen time" now
  means active time.
* Persistence moved to :mod:`database.database_manager`; this class is pure
  logic with no file I/O, so it is fully unit-testable.

The S4 accessors used by the UI are kept: ``avg_distance()``, ``avg_bpm()``,
``session_duration_seconds()``, ``format_screen_time()``, ``live_distance_cm``,
``live_bpm``, ``live_screen_time``.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class SessionStats:
    """Plain data snapshot of a session's aggregates (persisted to the DB)."""
    started_at_wall: float
    ended_at_wall: Optional[float]
    active_secs: float
    away_secs: float
    break_secs: float
    total_blinks: int
    long_closures: int
    avg_bpm: Optional[float]
    avg_distance_cm: Optional[float]
    breaks_completed: int
    breaks_skipped: int
    extra: dict = field(default_factory=dict)

    @property
    def duration_secs(self) -> float:
        return self.active_secs + self.away_secs + self.break_secs


class StatsTracker:
    """Aggregates real-time eye-health metrics for the current session."""

    TIME_CATEGORIES = ("active", "away", "break")

    def __init__(self):
        self._session_start_wall: Optional[float] = None
        self._session_end_wall: Optional[float] = None
        self._last_advance: Optional[float] = None
        self._time = {k: 0.0 for k in self.TIME_CATEGORIES}

        self._dist_sum = 0.0
        self._dist_count = 0
        self._bpm_sum = 0.0
        self._bpm_count = 0

        self.total_blinks = 0
        self.long_closures = 0
        self.breaks_completed = 0
        self.breaks_skipped = 0

        # Live display values (S4 names)
        self.live_distance_cm: float = 0.0
        self.live_bpm: float = 0.0
        self.live_screen_time: float = 0.0

    # ──────────────────────────────────────────────────────────────────────
    # Session lifecycle
    # ──────────────────────────────────────────────────────────────────────

    def start_session(self, wall_now: Optional[float] = None, mono_now: Optional[float] = None):
        self.__init__()
        self._session_start_wall = time.time() if wall_now is None else wall_now
        self._last_advance = time.monotonic() if mono_now is None else mono_now

    def end_session(self, wall_now: Optional[float] = None, mono_now: Optional[float] = None):
        if self._session_end_wall is not None:
            return                                   # idempotent (bug B11)
        self.advance_time("away", mono_now)          # close the last interval neutrally
        self._session_end_wall = time.time() if wall_now is None else wall_now

    @property
    def is_running(self) -> bool:
        return self._session_start_wall is not None and self._session_end_wall is None

    # ──────────────────────────────────────────────────────────────────────
    # Time accounting
    # ──────────────────────────────────────────────────────────────────────

    def advance_time(self, category: str, mono_now: Optional[float] = None) -> None:
        """Attribute the time since the last call to ``category``."""
        if category not in self._time:
            raise ValueError(f"Unknown time category: {category}")
        now = time.monotonic() if mono_now is None else mono_now
        if self._last_advance is None or not self.is_running:
            self._last_advance = now
            return
        dt = max(0.0, now - self._last_advance)
        self._last_advance = now
        self._time[category] += dt
        self.live_screen_time = self._time["active"]

    @property
    def active_secs(self) -> float:
        return self._time["active"]

    @property
    def away_secs(self) -> float:
        return self._time["away"]

    @property
    def break_secs(self) -> float:
        return self._time["break"]

    # ──────────────────────────────────────────────────────────────────────
    # Measurements
    # ──────────────────────────────────────────────────────────────────────

    def record_distance(self, distance_cm: Optional[float]) -> None:
        """Record one (1-Hz) distance sample; None / ≤0 are ignored."""
        if distance_cm is None or distance_cm <= 0:
            return
        self._dist_sum += distance_cm
        self._dist_count += 1
        self.live_distance_cm = distance_cm

    def record_bpm(self, bpm: Optional[float]) -> None:
        """Record one (1-Hz) BPM sample; None (insufficient data) is ignored."""
        if bpm is None or bpm < 0:
            return
        self._bpm_sum += bpm
        self._bpm_count += 1
        self.live_bpm = bpm

    def set_blink_totals(self, total_blinks: int, long_closures: int) -> None:
        self.total_blinks = int(total_blinks)
        self.long_closures = int(long_closures)

    def record_break(self, outcome: str = "completed") -> None:
        if outcome == "completed":
            self.breaks_completed += 1
        elif outcome == "skipped":
            self.breaks_skipped += 1
        else:
            raise ValueError(f"Unknown break outcome: {outcome}")

    # ──────────────────────────────────────────────────────────────────────
    # Aggregates (S4 API)
    # ──────────────────────────────────────────────────────────────────────

    @property
    def distance_sample_count(self) -> int:
        return self._dist_count

    @property
    def bpm_sample_count(self) -> int:
        return self._bpm_count

    @property
    def breaks_taken(self) -> int:
        """Completed breaks (S4 'breaks taken')."""
        return self.breaks_completed

    def avg_distance(self) -> float:
        return round(self._dist_sum / self._dist_count, 1) if self._dist_count else 0.0

    def avg_bpm(self) -> float:
        return round(self._bpm_sum / self._bpm_count, 1) if self._bpm_count else 0.0

    def session_duration_seconds(self) -> float:
        return round(sum(self._time.values()), 1)

    def update_screen_time(self) -> None:
        """S4 compatibility: live_screen_time is maintained by advance_time()."""
        self.live_screen_time = self._time["active"]

    def format_screen_time(self) -> str:
        return format_hms(self.live_screen_time)

    def snapshot(self) -> SessionStats:
        return SessionStats(
            started_at_wall=self._session_start_wall or 0.0,
            ended_at_wall=self._session_end_wall,
            active_secs=round(self.active_secs, 1),
            away_secs=round(self.away_secs, 1),
            break_secs=round(self.break_secs, 1),
            total_blinks=self.total_blinks,
            long_closures=self.long_closures,
            avg_bpm=self.avg_bpm() if self._bpm_count else None,
            avg_distance_cm=self.avg_distance() if self._dist_count else None,
            breaks_completed=self.breaks_completed,
            breaks_skipped=self.breaks_skipped,
        )


def format_hms(seconds: float) -> str:
    total = int(max(0, seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"
