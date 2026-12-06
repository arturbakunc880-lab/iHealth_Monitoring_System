"""SQLite persistence and recovery from a corrupt database (bug B12)."""

import sqlite3

from database.database_manager import SCHEMA_VERSION, DatabaseManager
from features.stats_tracker import SessionStats


def _stats(**kw):
    base = dict(started_at_wall=1_700_000_000.0, ended_at_wall=1_700_000_100.0,
                active_secs=80, away_secs=15, break_secs=5, total_blinks=17,
                long_closures=1, avg_bpm=12.3, avg_distance_cm=55.5,
                breaks_completed=1, breaks_skipped=2)
    base.update(kw)
    return SessionStats(**base)


def test_schema_created(db):
    assert db.get_meta("schema_version") == str(SCHEMA_VERSION)


def test_session_roundtrip_with_raw_rows(db):
    sid = db.create_session(1_700_000_000.0, "haar")
    db.save_session_progress(
        sid, _stats(),
        samples=[(1_700_000_001.0, 55.0, None, 1), (1_700_000_002.0, None, 12.0, 0)],
        blinks=[(1_700_000_001.5, 150.0)],
        breaks=[(1_700_000_050.0, 1_700_000_070.0, 20.0, "completed"),
                (1_700_000_080.0, 1_700_000_083.0, 3.0, "skipped")],
    )
    rows = db.list_sessions()
    assert len(rows) == 1
    r = rows[0]
    assert r["total_blinks"] == 17 and r["breaks_taken"] == 1 and r["breaks_skipped"] == 2
    assert r["duration_secs"] == 100 and r["active_secs"] == 80
    assert r["detector"] == "haar" and r["source"] == "live"
    assert db.count_rows("samples", sid) == 2
    assert db.count_rows("blinks", sid) == 1
    assert [b["outcome"] for b in db.list_breaks(sid)] == ["completed", "skipped"]


def test_progress_updates_same_row(db):
    sid = db.create_session(1_700_000_000.0)
    db.save_session_progress(sid, _stats(total_blinks=1))
    db.save_session_progress(sid, _stats(total_blinks=5))
    rows = db.list_sessions()
    assert len(rows) == 1 and rows[0]["total_blinks"] == 5


def test_failed_transaction_writes_nothing(db):
    sid = db.create_session(1_700_000_000.0)
    try:
        db.save_session_progress(sid, _stats(total_blinks=99),
                                 breaks=[(1.0, 2.0, 1.0, "invalid-outcome")])
    except sqlite3.IntegrityError:
        pass
    assert db.list_sessions()[0]["total_blinks"] is None   # summary update rolled back


def test_settings_roundtrip(db):
    db.set_setting("distance_calibration", {"a": 1})
    assert db.get_setting("distance_calibration") == {"a": 1}
    assert db.get_setting("missing", "dflt") == "dflt"


def test_discard_empty_and_cascade_delete(db):
    sid = db.create_session(1_700_000_000.0)
    assert db.discard_if_empty(sid) is True
    sid2 = db.create_session(1_700_000_000.0)
    db.save_session_progress(sid2, _stats(), blinks=[(1.0, 100.0)])
    assert db.discard_if_empty(sid2) is False
    db.delete_session(sid2)
    assert db.count_rows("blinks") == 0


def test_list_sessions_limit_returns_newest(db):
    for i in range(5):
        db.create_session(1_700_000_000.0 + i * 60)
    rows = db.list_sessions(limit=2)
    assert [r["id"] for r in rows] == [4, 5]


def test_corrupt_database_is_preserved_and_replaced(tmp_path):
    path = tmp_path / "ihealth.db"
    path.write_bytes(b"this is definitely not a sqlite database" * 100)
    mgr = DatabaseManager(path)
    try:
        assert mgr.recovery_message and "damaged" in mgr.recovery_message
        assert any(p.name.startswith("ihealth.db.corrupt-") for p in tmp_path.iterdir())
        sid = mgr.create_session(1_700_000_000.0)
        assert sid == 1
    finally:
        mgr.close()


def test_database_survives_reopen(tmp_path):
    path = tmp_path / "ihealth.db"
    a = DatabaseManager(path)
    a.create_session(1_700_000_000.0)
    a.close()
    b = DatabaseManager(path)
    try:
        assert len(b.list_sessions()) == 1 and b.recovery_message is None
    finally:
        b.close()
