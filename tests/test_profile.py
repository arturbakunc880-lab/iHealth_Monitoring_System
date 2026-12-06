"""The hidden local profile: default profile, history adoption, per-profile data, schema migration."""

import sqlite3
import time

import pytest

from core.monitoring_session import MonitoringSession
from database.database_manager import DatabaseManager
from database.statistics import lifetime_summary, period_summary
from features.accounts import AccountService
from features.stats_tracker import SessionStats
from utils.config import AppConfig
from utils.user_settings import UserSettings


@pytest.fixture
def acc(db):
    return AccountService(db)


def test_default_profile_is_created_once(acc):
    p, _adopted = acc.default_profile()
    assert p.username == "user" and acc.count() == 1
    assert acc.remembered().id == p.id
    again, adopted = acc.default_profile()
    assert again.id == p.id and adopted == 0 and acc.count() == 1


def test_default_profile_uses_existing_profile(acc):
    existing, _ = acc.create_profile("artur")
    p, _ = acc.default_profile()
    assert p.id == existing.id and acc.count() == 1


def test_profiles_keep_separate_data(db, acc):
    a, _ = acc.create_profile("artur")
    b, _ = acc.create_profile("anna")
    now = time.time()
    for pid, active in ((a.id, 600), (b.id, 1200)):
        sid = db.create_session(now - 3000, "haar", pid)
        db.save_session_progress(sid, SessionStats(now - 3000, now, active, 0, 0, 10, 0, 12.0, 55.0, 1, 0),
                                 blinks=[(now - 2000, 150.0)])
    assert period_summary(db, 0, now + 1, a.id).active_secs == 600
    assert period_summary(db, 0, now + 1, b.id).active_secs == 1200
    assert lifetime_summary(db).active_secs == 1800


def test_first_account_adopts_existing_history_and_settings(db, acc):
    sid = db.create_session(time.time() - 100, "haar")                     # pre-account session
    db.set_setting("user_settings", {"theme": "light"})
    db.set_setting("distance_calibration", {"reference_distance_cm": 50, "reference_width_px": 240,
                                            "reference_frame_width_px": 640})
    first, adopted = acc.create_profile("artur")
    second, adopted2 = acc.create_profile("anna")
    assert adopted == 1 and adopted2 == 0
    assert db.query("SELECT profile_id FROM sessions WHERE id=?", (sid,))[0][0] == first.id
    assert UserSettings.load(db, first.id).theme == "light"
    assert UserSettings.load(db, second.id).theme == "dark"
    assert db.get_setting(f"distance_calibration:{first.id}")["reference_distance_cm"] == 50


def test_monitoring_session_uses_profile(db, acc, clock):
    p, _ = acc.create_profile("artur")
    s = MonitoringSession(db, AppConfig(), mono_clock=clock.mono, wall_clock=clock.wall, profile_id=p.id)
    s.start("test")
    assert db.query("SELECT profile_id FROM sessions WHERE id=?", (s.session_id,))[0][0] == p.id
    assert [r["id"] for r in s.history()] == [s.session_id]


def test_v1_database_is_migrated_in_place(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    from database.database_manager import _SCHEMA_V1
    conn.executescript(_SCHEMA_V1)
    conn.execute("INSERT INTO meta VALUES('schema_version', '1')")
    conn.execute("INSERT INTO sessions(started_at, started_ts) VALUES('2026-01-01 10:00:00', 1767261600)")
    conn.commit()
    conn.close()
    db = DatabaseManager(path)
    try:
        assert db.schema_version == 2
        assert db.query("SELECT profile_id FROM sessions")[0][0] is None
        p, adopted = AccountService(db).create_profile("artur")
        assert adopted == 1
    finally:
        db.close()
