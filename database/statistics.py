"""
database/statistics.py
──────────────────────
Read-only aggregation queries for the Overview, Eye Health, Statistics,
Reports and Profiles screens.  Everything is computed from real stored data:

* ``sessions``  → per-day and per-period totals (screen time, blinks,
  breaks, averages).  Sessions are attributed to the local day they started.
* ``samples``   → per-hour screen time / blink rate / distance (1-Hz samples).
* ``blinks``    → blink-duration statistics and per-hour blink counts.
* ``breaks``    → break events.

Every function takes an optional ``profile_id``: with it, only that
account's data is used (S5 accounts); without it, all data (tests, tools).

Averages are weighted by active screen time.  S4-imported sessions are used
for screen time, distance and breaks, but **not** for blink-rate averages or
blink totals (S4 computed those incorrectly — audit bugs B1/B2).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Optional

from database.database_manager import DatabaseManager

BLINK_DURATION_BINS = [(70, 150), (150, 250), (250, 400), (400, 600)]


def day_start_ts(d: date) -> float:
    return datetime.combine(d, time.min).timestamp()


def day_range_ts(first: date, days: int) -> tuple[float, float]:
    return day_start_ts(first), day_start_ts(first + timedelta(days=days))


@dataclass
class Aggregate:
    sessions: int = 0
    active_secs: float = 0.0
    away_secs: float = 0.0
    break_secs: float = 0.0
    blinks: Optional[int] = None
    long_closures: int = 0
    avg_bpm: Optional[float] = None
    avg_distance_cm: Optional[float] = None
    breaks_completed: int = 0
    breaks_skipped: int = 0

    @property
    def breaks_total(self) -> int:
        return self.breaks_completed + self.breaks_skipped

    @property
    def break_compliance(self) -> Optional[float]:
        """Share of breaks completed (None when no breaks happened)."""
        return self.breaks_completed / self.breaks_total if self.breaks_total else None


@dataclass
class DayStats(Aggregate):
    day: date = field(default_factory=date.today)


@dataclass
class HourStats:
    hour: int
    active_minutes: float = 0.0
    avg_bpm: Optional[float] = None
    avg_distance_cm: Optional[float] = None
    blinks: int = 0
    breaks_completed: int = 0
    breaks_skipped: int = 0


def _weighted(pairs: list[tuple[float, float]]) -> Optional[float]:
    """Weighted mean of (value, weight); falls back to a plain mean."""
    if not pairs:
        return None
    total_w = sum(w for _v, w in pairs)
    if total_w > 0:
        return round(sum(v * w for v, w in pairs) / total_w, 1)
    return round(sum(v for v, _w in pairs) / len(pairs), 1)


def aggregate_rows(rows, target: Optional[Aggregate] = None) -> Aggregate:
    agg = target or Aggregate()
    bpm_pairs, dist_pairs = [], []
    blinks_known = False
    blinks = 0
    for r in rows:
        agg.sessions += 1
        active = r["active_secs"] or 0.0
        agg.active_secs += active
        agg.away_secs += r["away_secs"] or 0.0
        agg.break_secs += r["break_secs"] or 0.0
        agg.long_closures += r["long_closures"] or 0
        agg.breaks_completed += r["breaks_completed"] or 0
        agg.breaks_skipped += r["breaks_skipped"] or 0
        reliable = not r["legacy_unreliable"]
        if r["total_blinks"] is not None and reliable:
            blinks_known = True
            blinks += r["total_blinks"]
        if r["avg_bpm"] is not None and reliable:
            bpm_pairs.append((r["avg_bpm"], active))
        if r["avg_distance_cm"] is not None:
            dist_pairs.append((r["avg_distance_cm"], active))
    agg.blinks = blinks if blinks_known else None
    agg.avg_bpm = _weighted(bpm_pairs)
    agg.avg_distance_cm = _weighted(dist_pairs)
    return agg


def _pf(profile_id: Optional[int], alias: str = "") -> tuple[str, tuple]:
    """SQL fragment + params restricting rows to one profile."""
    if profile_id is None:
        return "", ()
    col = f"{alias}.profile_id" if alias else "profile_id"
    return f" AND {col} = ?", (profile_id,)


def _raw_pf(profile_id: Optional[int]) -> tuple[str, tuple]:
    """Filter for raw tables (samples/blinks/breaks) through their session."""
    if profile_id is None:
        return "", ()
    return " AND session_id IN (SELECT id FROM sessions WHERE profile_id = ?)", (profile_id,)


def _sessions_between(db: DatabaseManager, start_ts: float, end_ts: float,
                      profile_id: Optional[int] = None):
    f, fp = _pf(profile_id)
    return db.query("SELECT * FROM sessions WHERE started_ts >= ? AND started_ts < ?" + f +
                    " ORDER BY started_ts", (start_ts, end_ts) + fp)


def period_summary(db: DatabaseManager, start_ts: float, end_ts: float,
                   profile_id: Optional[int] = None) -> Aggregate:
    return aggregate_rows(_sessions_between(db, start_ts, end_ts, profile_id))


def daily_stats(db: DatabaseManager, first_day: date, days: int,
                profile_id: Optional[int] = None) -> list[DayStats]:
    start_ts, end_ts = day_range_ts(first_day, days)
    buckets: dict[date, list] = {first_day + timedelta(days=i): [] for i in range(days)}
    for r in _sessions_between(db, start_ts, end_ts, profile_id):
        d = datetime.fromtimestamp(r["started_ts"]).date()
        if d in buckets:
            buckets[d].append(r)
    return [aggregate_rows(rows, DayStats(day=d)) for d, rows in buckets.items()]


def hourly_stats(db: DatabaseManager, day: date, sample_interval_s: float = 1.0,
                 profile_id: Optional[int] = None) -> list[HourStats]:
    start_ts, end_ts = day_range_ts(day, 1)
    f, fp = _raw_pf(profile_id)
    hours = {h: HourStats(hour=h) for h in range(24)}

    def hour_of(ts: float) -> int:
        return datetime.fromtimestamp(ts).hour

    # Python-side bucketing keeps local-time handling identical to the UI.
    samples_by_hour: dict[int, list] = {h: [] for h in range(24)}
    for r in db.query("SELECT ts, present, bpm, distance_cm FROM samples "
                      "WHERE ts >= ? AND ts < ?" + f, (start_ts, end_ts) + fp):
        samples_by_hour[hour_of(r["ts"])].append(r)
    for h, hs in hours.items():
        rows = samples_by_hour[h]
        if not rows:
            continue
        hs.active_minutes = round(sum(r["present"] for r in rows) * sample_interval_s / 60.0, 1)
        bpms = [r["bpm"] for r in rows if r["bpm"] is not None]
        dists = [r["distance_cm"] for r in rows if r["distance_cm"] is not None]
        hs.avg_bpm = round(sum(bpms) / len(bpms), 1) if bpms else None
        hs.avg_distance_cm = round(sum(dists) / len(dists), 1) if dists else None
    for r in db.query("SELECT ts FROM blinks WHERE ts >= ? AND ts < ?" + f, (start_ts, end_ts) + fp):
        hours[hour_of(r["ts"])].blinks += 1
    for r in db.query("SELECT started_ts, outcome FROM breaks WHERE started_ts >= ? AND started_ts < ?" + f,
                      (start_ts, end_ts) + fp):
        hs = hours[hour_of(r["started_ts"])]
        if r["outcome"] == "completed":
            hs.breaks_completed += 1
        else:
            hs.breaks_skipped += 1
    return [hours[h] for h in range(24)]


@dataclass
class BlinkDurationStats:
    count: int
    avg_ms: Optional[float]
    bins: list[tuple[str, int]]


def blink_duration_stats(db: DatabaseManager, start_ts: float, end_ts: float,
                         profile_id: Optional[int] = None) -> BlinkDurationStats:
    f, fp = _raw_pf(profile_id)
    rows = db.query("SELECT duration_ms FROM blinks WHERE ts >= ? AND ts < ?" + f,
                    (start_ts, end_ts) + fp)
    durations = [r["duration_ms"] for r in rows]
    bins = []
    for lo, hi in BLINK_DURATION_BINS:
        n = sum(1 for d in durations if lo <= d < hi or (hi == BLINK_DURATION_BINS[-1][1] and d == hi))
        bins.append((f"{lo}–{hi} ms", n))
    avg = round(sum(durations) / len(durations), 0) if durations else None
    return BlinkDurationStats(len(durations), avg, bins)


@dataclass
class LifetimeSummary(Aggregate):
    first_session: Optional[datetime] = None
    live_sessions: int = 0


def lifetime_summary(db: DatabaseManager, profile_id: Optional[int] = None) -> LifetimeSummary:
    f, fp = _pf(profile_id)
    rows = db.query("SELECT * FROM sessions WHERE 1=1" + f + " ORDER BY started_ts", fp)
    out = aggregate_rows(rows, LifetimeSummary())
    if rows:
        out.first_session = datetime.fromtimestamp(rows[0]["started_ts"])
    out.live_sessions = sum(1 for r in rows if r["source"] == "live")
    return out


def recent_activity(db: DatabaseManager, limit: int = 6,
                    exclude_session_id: Optional[int] = None,
                    profile_id: Optional[int] = None) -> list[dict]:
    """Latest sessions and breaks merged into one timeline (newest first)."""
    events = []
    f, fp = _pf(profile_id)
    rf, rfp = _raw_pf(profile_id)
    for r in db.query("SELECT * FROM sessions WHERE id IS NOT ?" + f + " ORDER BY started_ts DESC LIMIT ?",
                      (exclude_session_id,) + fp + (limit,)):
        total = (r["active_secs"] or 0) + (r["away_secs"] or 0) + (r["break_secs"] or 0)
        events.append({
            "kind": "session", "ts": r["started_ts"], "icon": "monitor",
            "tone": "info" if r["source"] == "live" else "neutral",
            "title": "Monitoring session" + (" (imported from S4)" if r["source"] == "s4_import" else ""),
            "detail": f"{fmt_duration(r['active_secs'] or 0)} screen time · {fmt_duration(total)} total",
        })
    for r in db.query("SELECT * FROM breaks WHERE 1=1" + rf + " ORDER BY started_ts DESC LIMIT ?",
                      rfp + (limit,)):
        done = r["outcome"] == "completed"
        events.append({
            "kind": "break", "ts": r["started_ts"], "icon": "coffee" if done else "skip-forward",
            "tone": "success" if done else "warning",
            "title": "Break completed" if done else "Break skipped",
            "detail": f"{r['duration_secs']:.0f} s",
        })
    events.sort(key=lambda e: e["ts"], reverse=True)
    return events[:limit]


def sessions_between(db: DatabaseManager, start_ts: float, end_ts: float,
                     profile_id: Optional[int] = None) -> list[dict]:
    return [DatabaseManager._session_row_to_dict(r)
            for r in _sessions_between(db, start_ts, end_ts, profile_id)]


def fmt_duration(seconds: float) -> str:
    """'1h 05m', '12m', '45s'."""
    s = int(max(0, seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m"
    return f"{sec}s"
