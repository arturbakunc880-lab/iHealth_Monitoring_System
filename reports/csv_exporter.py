"""
reports/csv_exporter.py
───────────────────────
Exports monitoring data for a period as CSV files (opens in Excel, Google
Sheets, LibreOffice).  Uses only the standard library.

Files written into ``<out_dir>/iHealth_<label>_<timestamp>/``:

  sessions.csv        one row per monitoring session
  daily_summary.csv   one row per day in the period
  blinks.csv          every recorded blink (time, duration)
  measurements.csv    1-Hz distance / blink-rate / presence samples
  breaks.csv          every 20-20-20 break (completed or skipped)

Encoding is UTF-8 with BOM so Excel on Windows detects it correctly.
PDF and native Excel (.xlsx) reports are Phase 6.
"""

from __future__ import annotations

import csv
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from database.database_manager import DatabaseManager
from database.statistics import daily_stats

ENCODING = "utf-8-sig"


def default_export_dir() -> Path:
    docs = Path.home() / "Documents"
    base = docs if docs.is_dir() else Path.home()
    return base / "iHealth Reports"


def _iso(ts) -> str:
    return "" if ts is None else datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def _r(v, digits=1):
    return "" if v is None else round(v, digits)


@dataclass
class ExportResult:
    folder: Path
    files: list[Path] = field(default_factory=list)
    rows: dict[str, int] = field(default_factory=dict)


def export_csv(db: DatabaseManager, start_ts: float, end_ts: float, out_dir: Path,
               label: str = "report", profile_id: int | None = None) -> ExportResult:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in label)
    folder = Path(out_dir) / f"iHealth_{safe}_{stamp}"
    folder.mkdir(parents=True, exist_ok=False)
    result = ExportResult(folder)

    def write(name: str, header: list[str], rows: list[list]) -> None:
        path = folder / name
        with open(path, "w", newline="", encoding=ENCODING) as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(rows)
        result.files.append(path)
        result.rows[name] = len(rows)

    pf, pfp = ("", ()) if profile_id is None else (" AND profile_id = ?", (profile_id,))
    rf, rfp = ("", ()) if profile_id is None else (
        " AND session_id IN (SELECT id FROM sessions WHERE profile_id = ?)", (profile_id,))
    sessions = db.query("SELECT * FROM sessions WHERE started_ts >= ? AND started_ts < ?" + pf +
                        " ORDER BY started_ts", (start_ts, end_ts) + pfp)
    write("sessions.csv",
          ["session_id", "start", "end", "screen_time_min", "away_min", "break_min",
           "total_blinks", "avg_blink_rate_per_min", "avg_distance_cm", "breaks_completed",
           "breaks_skipped", "long_closures", "detector", "source", "s4_values_unreliable"],
          [[r["id"], r["started_at"], r["ended_at"] or "",
            _r((r["active_secs"] or 0) / 60), _r((r["away_secs"] or 0) / 60),
            _r((r["break_secs"] or 0) / 60),
            "" if r["total_blinks"] is None else r["total_blinks"], _r(r["avg_bpm"]),
            _r(r["avg_distance_cm"]), r["breaks_completed"], r["breaks_skipped"],
            r["long_closures"], r["detector"] or "", r["source"],
            "yes" if r["legacy_unreliable"] else "no"] for r in sessions])

    first = datetime.fromtimestamp(start_ts).date() if start_ts > 0 else (
        datetime.fromtimestamp(sessions[0]["started_ts"]).date() if sessions else date.today())
    last = datetime.fromtimestamp(max(start_ts, end_ts - 1)).date()
    days = max(1, min(3660, (last - first).days + 1))
    write("daily_summary.csv",
          ["date", "sessions", "screen_time_min", "away_min", "total_blinks",
           "avg_blink_rate_per_min", "avg_distance_cm", "breaks_completed", "breaks_skipped",
           "long_closures"],
          [[d.day.isoformat(), d.sessions, _r(d.active_secs / 60), _r(d.away_secs / 60),
            "" if d.blinks is None else d.blinks, _r(d.avg_bpm), _r(d.avg_distance_cm),
            d.breaks_completed, d.breaks_skipped, d.long_closures]
           for d in daily_stats(db, first, days, profile_id) if d.sessions])

    write("blinks.csv", ["session_id", "time", "duration_ms"],
          [[r["session_id"], _iso(r["ts"]), _r(r["duration_ms"])] for r in db.query(
              "SELECT * FROM blinks WHERE ts >= ? AND ts < ?" + rf + " ORDER BY ts",
              (start_ts, end_ts) + rfp)])

    write("measurements.csv",
          ["session_id", "time", "distance_cm", "blink_rate_per_min", "user_present"],
          [[r["session_id"], _iso(r["ts"]), _r(r["distance_cm"]), _r(r["bpm"]),
            "yes" if r["present"] else "no"] for r in db.query(
              "SELECT * FROM samples WHERE ts >= ? AND ts < ?" + rf + " ORDER BY ts",
              (start_ts, end_ts) + rfp)])

    write("breaks.csv", ["session_id", "start", "end", "duration_s", "outcome"],
          [[r["session_id"], _iso(r["started_ts"]), _iso(r["ended_ts"]),
            _r(r["duration_secs"]), r["outcome"]] for r in db.query(
              "SELECT * FROM breaks WHERE started_ts >= ? AND started_ts < ?" + rf +
              " ORDER BY started_ts", (start_ts, end_ts) + rfp)])
    return result


def period_bounds(period: str, today: date | None = None) -> tuple[float, float, str]:
    """(start_ts, end_ts, label) for 'today' | 'week' | 'month' | 'all'."""
    today = today or date.today()
    tomorrow = datetime.combine(today + timedelta(days=1), datetime.min.time()).timestamp()
    if period == "today":
        start = today
    elif period == "week":
        start = today - timedelta(days=6)
    elif period == "month":
        start = today - timedelta(days=29)
    else:
        return 0.0, tomorrow, "all_time"
    return datetime.combine(start, datetime.min.time()).timestamp(), tomorrow, period
