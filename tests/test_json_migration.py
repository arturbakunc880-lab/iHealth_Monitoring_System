"""One-time S4 stats.json import: backup, atomicity, idempotency, bad files."""

import json
import shutil
from pathlib import Path

from database.json_migration import MIGRATION_FLAG, migrate_legacy_stats

REAL_S4_FILE = Path(__file__).resolve().parent.parent / "data" / "stats.json"


def test_migrates_real_s4_file_with_backup(db, tmp_path):
    legacy = tmp_path / "stats.json"
    shutil.copy2(REAL_S4_FILE, legacy)
    original_bytes = legacy.read_bytes()
    n_records = len(json.loads(original_bytes))

    result = migrate_legacy_stats(db, legacy, tmp_path / "backups")

    assert result.status == "migrated"
    assert result.imported == n_records
    assert result.backup_path.exists()
    assert result.backup_path.read_bytes() == original_bytes   # exact backup
    assert legacy.read_bytes() == original_bytes                # original untouched

    rows = db.list_sessions()
    assert len(rows) == n_records
    assert all(r["source"] == "s4_import" and r["legacy_unreliable"] for r in rows)
    # S4's fake "300 blinks" is not carried over as a real blink count
    assert all(r["total_blinks"] is None for r in rows)
    # S4 stored 0.0 for "no distance data"
    first_zero = [r for r in rows if r["start_time"] == "2026-04-23 00:34:34"][0]
    assert first_zero["avg_distance_cm"] is None


def test_migration_runs_only_once(db, tmp_path):
    legacy = tmp_path / "stats.json"
    shutil.copy2(REAL_S4_FILE, legacy)
    migrate_legacy_stats(db, legacy, tmp_path / "b")
    again = migrate_legacy_stats(db, legacy, tmp_path / "b")
    assert again.status == "already_done"
    assert len(db.list_sessions()) == len(json.loads(legacy.read_text()))


def test_missing_file(db, tmp_path):
    result = migrate_legacy_stats(db, tmp_path / "nope.json", tmp_path / "b")
    assert result.status == "not_found"
    assert db.get_meta(MIGRATION_FLAG) is None


def test_corrupt_json_is_backed_up_and_reported(db, tmp_path):
    legacy = tmp_path / "stats.json"
    legacy.write_text('[{"start_time": "2026-01-01 10:00:00", ')   # truncated write
    result = migrate_legacy_stats(db, legacy, tmp_path / "b")
    assert result.status == "failed"
    assert result.backup_path.exists()
    assert db.list_sessions() == []
    assert legacy.exists()


def test_invalid_records_are_skipped(db, tmp_path):
    legacy = tmp_path / "stats.json"
    legacy.write_text(json.dumps([
        {"start_time": "2026-01-01 10:00:00", "duration_secs": 60, "avg_bpm": 14,
         "avg_distance_cm": 50, "breaks_taken": 1, "total_blinks": 300},
        {"start_time": "garbage"},
        "not a dict",
    ]))
    result = migrate_legacy_stats(db, legacy, tmp_path / "b")
    assert result.status == "migrated" and result.imported == 1 and result.skipped == 2
    row = db.list_sessions()[0]
    assert row["active_secs"] == 60 and row["breaks_taken"] == 1 and row["avg_bpm"] == 14
