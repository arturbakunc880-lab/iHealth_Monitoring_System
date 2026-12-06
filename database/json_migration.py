"""
database/json_migration.py
──────────────────────────
One-time import of the S4 history file ``data/stats.json`` into SQLite.

Safety rules
------------
1. **Backup first**: the file is copied to ``<data dir>/backups/`` *before*
   it is parsed.  If the backup cannot be written, nothing is imported.
2. **The original file is never modified or deleted.**
3. **Atomic**: all sessions and the "migration done" flag are written in a
   single transaction — a crash leaves either everything or nothing.
4. **Idempotent**: the flag prevents re-imports; duplicate start times are
   skipped as well.
5. **Honest data**: S4 saved the number of BPM *samples* as
   ``total_blinks`` (audit bug B2) and its BPM formula over-estimated
   (bug B1).  Imported sessions therefore store ``total_blinks = NULL``
   and are flagged ``legacy_unreliable = 1``; the raw record is kept in
   ``legacy_json``.
"""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from database.database_manager import DatabaseManager

MIGRATION_FLAG = "s4_json_migration"


@dataclass
class MigrationResult:
    status: str                    # not_found | already_done | migrated | failed
    imported: int = 0
    skipped: int = 0
    backup_path: Optional[Path] = None
    message: str = ""


def _parse_local(text: str) -> Optional[float]:
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").timestamp()
    except (TypeError, ValueError):
        return None


def _num(value, default: Optional[float] = None) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default
    return f if f == f else default            # NaN guard


def _convert_record(rec: dict) -> Optional[dict]:
    """Convert one S4 record; returns None if it cannot be used."""
    if not isinstance(rec, dict):
        return None
    started_at = rec.get("start_time") or rec.get("session_id")
    started_ts = _parse_local(started_at) if isinstance(started_at, str) else None
    if started_ts is None:
        return None
    duration = max(0.0, _num(rec.get("duration_secs"), 0.0) or 0.0)
    ended_ts = _parse_local(rec.get("end_time", "")) or started_ts + duration
    dist = _num(rec.get("avg_distance_cm"))
    bpm = _num(rec.get("avg_bpm"))
    return {
        "started_at": started_at,
        "started_ts": started_ts,
        "ended_at": datetime.fromtimestamp(ended_ts).strftime("%Y-%m-%d %H:%M:%S"),
        "ended_ts": ended_ts,
        # S4 had no presence detection: its whole duration was "screen time".
        "active_secs": duration,
        # S4 stored 0.0 for "no data"; keep that as NULL instead.
        "avg_distance_cm": dist if dist and dist > 0 else None,
        "avg_bpm": bpm if bpm and bpm > 0 else None,
        "breaks_completed": int(_num(rec.get("breaks_taken"), 0) or 0),
        "legacy_json": json.dumps(rec, ensure_ascii=False),
    }


def migrate_legacy_stats(
    db: DatabaseManager, legacy_file: Path, backups_dir: Path
) -> MigrationResult:
    if db.get_meta(MIGRATION_FLAG):
        return MigrationResult("already_done", message="S4 data was already imported.")
    if not legacy_file.exists():
        return MigrationResult("not_found", message="No S4 stats.json found; nothing to import.")

    # 1) Backup BEFORE touching anything.
    backups_dir.mkdir(parents=True, exist_ok=True)
    backup = backups_dir / f"stats_s4_backup_{time.strftime('%Y%m%d-%H%M%S')}.json"
    try:
        shutil.copy2(legacy_file, backup)
    except OSError as exc:
        return MigrationResult("failed", message=f"Could not back up {legacy_file}: {exc}. "
                                                 "S4 data was not imported.")

    # 2) Parse.
    try:
        with open(legacy_file, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        db.set_meta(MIGRATION_FLAG, f"failed: unreadable ({exc.__class__.__name__})")
        return MigrationResult(
            "failed", backup_path=backup,
            message=f"S4 stats.json is unreadable ({exc}). A copy was kept at {backup}.",
        )
    if not isinstance(data, list):
        db.set_meta(MIGRATION_FLAG, "failed: not a list")
        return MigrationResult("failed", backup_path=backup,
                               message=f"S4 stats.json has an unexpected format. Copy kept at {backup}.")

    rows, skipped = [], 0
    for rec in data:
        row = _convert_record(rec)
        if row is None:
            skipped += 1
        else:
            rows.append(row)

    # 3) Atomic import + flag.
    flag_value = f"done {time.strftime('%Y-%m-%d %H:%M:%S')}; backup={backup.name}"
    imported = db.import_legacy_sessions(rows, (MIGRATION_FLAG, flag_value))
    skipped += len(rows) - imported
    return MigrationResult(
        "migrated", imported=imported, skipped=skipped, backup_path=backup,
        message=f"Imported {imported} S4 session(s) ({skipped} skipped). Backup: {backup}",
    )
