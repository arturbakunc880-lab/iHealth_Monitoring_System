"""
database/database_manager.py
────────────────────────────
SQLite storage for iHealth (replaces S4's single JSON file).

Why SQLite (bug B12 and future phases)
--------------------------------------
* S4 rewrote the entire ``stats.json`` every 10 s; a crash mid-write
  corrupted it and the next save silently replaced all history with [].
  SQLite writes are transactional: either a whole save happens or nothing.
* Raw measurements (blinks, 1-Hz samples, breaks) can be stored, which the
  daily/weekly/monthly statistics and reports of later phases require.
* It ships with Python — no extra dependency.

Reliability measures
--------------------
* WAL journal mode + ``synchronous=NORMAL``: crash-safe and fast.
* Every write runs in a transaction under a lock (the connection is shared
  between the camera worker thread and the UI thread).
* On open, ``PRAGMA quick_check`` runs.  A corrupt file is renamed to
  ``ihealth.db.corrupt-<timestamp>`` (never deleted) and a fresh database
  is created; the UI shows ``recovery_message``.

Schema versioning: ``meta.schema_version`` lets later phases (profiles,
fatigue history) add tables through ordered migrations.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

from features.stats_tracker import SessionStats

SCHEMA_VERSION = 2

_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at        TEXT    NOT NULL,          -- local time 'YYYY-MM-DD HH:MM:SS'
    started_ts        REAL    NOT NULL,          -- unix epoch seconds
    ended_at          TEXT,
    ended_ts          REAL,
    active_secs       REAL    NOT NULL DEFAULT 0,
    away_secs         REAL    NOT NULL DEFAULT 0,
    break_secs        REAL    NOT NULL DEFAULT 0,
    total_blinks      INTEGER,                   -- NULL = unknown (S4 import)
    long_closures     INTEGER NOT NULL DEFAULT 0,
    avg_bpm           REAL,
    avg_distance_cm   REAL,
    breaks_completed  INTEGER NOT NULL DEFAULT 0,
    breaks_skipped    INTEGER NOT NULL DEFAULT 0,
    detector          TEXT,
    source            TEXT    NOT NULL DEFAULT 'live',   -- 'live' | 's4_import'
    legacy_unreliable INTEGER NOT NULL DEFAULT 0,
    legacy_json       TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_started ON sessions(started_ts);

CREATE TABLE IF NOT EXISTS samples (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    ts          REAL    NOT NULL,
    distance_cm REAL,
    bpm         REAL,
    present     INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_samples_session ON samples(session_id, ts);

CREATE TABLE IF NOT EXISTS blinks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    ts          REAL    NOT NULL,
    duration_ms REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_blinks_session ON blinks(session_id, ts);

CREATE TABLE IF NOT EXISTS breaks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    started_ts    REAL    NOT NULL,
    ended_ts      REAL    NOT NULL,
    duration_secs REAL    NOT NULL,
    outcome       TEXT    NOT NULL CHECK (outcome IN ('completed', 'skipped'))
);
CREATE INDEX IF NOT EXISTS idx_breaks_session ON breaks(session_id);
"""


# Schema v2 (accounts & care): local profiles, per-profile sessions, symptom
# reports, doctors and appointments.  Applied as an in-place migration.
_SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS profiles (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    email          TEXT    NOT NULL DEFAULT '',
    display_name   TEXT    NOT NULL DEFAULT '',
    avatar_color   TEXT    NOT NULL DEFAULT 'teal',
    password_hash  TEXT    NOT NULL,          -- PBKDF2-HMAC-SHA256, hex
    password_salt  TEXT    NOT NULL,          -- hex
    iterations     INTEGER NOT NULL,
    recovery_hash  TEXT    NOT NULL,
    recovery_salt  TEXT    NOT NULL,
    created_at     REAL    NOT NULL,
    last_login_at  REAL
);
ALTER TABLE sessions ADD COLUMN profile_id INTEGER REFERENCES profiles(id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS idx_sessions_profile ON sessions(profile_id, started_ts);

CREATE TABLE IF NOT EXISTS symptom_reports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id  INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    ts          REAL    NOT NULL,
    symptoms    TEXT    NOT NULL,            -- JSON list of symptom keys
    severity    TEXT    NOT NULL,            -- mild | moderate | severe
    other_text  TEXT    NOT NULL DEFAULT '',
    notes       TEXT    NOT NULL DEFAULT '',
    advice      TEXT    NOT NULL DEFAULT ''  -- JSON of the guidance shown
);
CREATE INDEX IF NOT EXISTS idx_symptoms_profile ON symptom_reports(profile_id, ts);

CREATE TABLE IF NOT EXISTS doctors (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id  INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    name        TEXT    NOT NULL,
    specialty   TEXT    NOT NULL DEFAULT '',
    clinic      TEXT    NOT NULL DEFAULT '',
    address     TEXT    NOT NULL DEFAULT '',
    phone       TEXT    NOT NULL DEFAULT '',
    notes       TEXT    NOT NULL DEFAULT '',
    preferred   INTEGER NOT NULL DEFAULT 0,
    created_at  REAL    NOT NULL
);

CREATE TABLE IF NOT EXISTS appointments (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id         INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    doctor_id          INTEGER REFERENCES doctors(id) ON DELETE SET NULL,
    doctor_name        TEXT    NOT NULL,     -- snapshot, kept if the doctor is deleted
    clinic             TEXT    NOT NULL DEFAULT '',
    address            TEXT    NOT NULL DEFAULT '',
    starts_at          REAL    NOT NULL,
    duration_min       INTEGER NOT NULL DEFAULT 30,
    reason             TEXT    NOT NULL DEFAULT '',
    symptom_report_id  INTEGER REFERENCES symptom_reports(id) ON DELETE SET NULL,
    status             TEXT    NOT NULL DEFAULT 'upcoming'
                       CHECK (status IN ('upcoming', 'completed', 'cancelled')),
    reminder_min       INTEGER NOT NULL DEFAULT 60,
    reminded           INTEGER NOT NULL DEFAULT 0,
    created_at         REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_appointments_profile ON appointments(profile_id, starts_at);
"""


def fmt_local(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


class DatabaseManager:
    """Thread-safe wrapper around a single SQLite connection."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.recovery_message: Optional[str] = None
        self._lock = threading.RLock()
        self._conn = self._open_with_recovery()

    # ──────────────────────────────────────────────────────────────────────
    # Opening / schema
    # ──────────────────────────────────────────────────────────────────────

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _open_with_recovery(self) -> sqlite3.Connection:
        try:
            conn = self._connect()
            result = conn.execute("PRAGMA quick_check").fetchone()[0]
            if result != "ok":
                raise sqlite3.DatabaseError(f"integrity check failed: {result}")
            self._init_schema(conn)
            return conn
        except sqlite3.DatabaseError as exc:
            try:
                conn.close()  # type: ignore[possibly-undefined]
            except Exception:
                pass
            stamp = time.strftime("%Y%m%d-%H%M%S")
            moved = []
            for suffix in ("", "-wal", "-shm"):
                src = Path(str(self.path) + suffix)
                if src.exists():
                    dst = Path(f"{self.path}{suffix}.corrupt-{stamp}")
                    src.replace(dst)
                    moved.append(dst.name)
            self.recovery_message = (
                f"The iHealth database was damaged ({exc}). It was kept as "
                f"{', '.join(moved) or 'n/a'} and a new database was created."
            )
            conn = self._connect()
            self._init_schema(conn)
            return conn

    @staticmethod
    def _init_schema(conn: sqlite3.Connection) -> None:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        with conn:
            conn.executescript(_SCHEMA_V1)
            row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            version = int(row["value"]) if row is not None else 1
            if row is None:
                conn.execute("INSERT INTO meta(key, value) VALUES('schema_version', '1')")
        if version < 2:
            DatabaseManager._migrate_to_v2(conn)

    @staticmethod
    def _migrate_to_v2(conn: sqlite3.Connection) -> None:
        """v1 → v2: accounts and care tables (one transaction)."""
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(sessions)")}
        statements = [s.strip() for s in _SCHEMA_V2.split(";") if s.strip()]
        conn.execute("BEGIN")
        try:
            for stmt in statements:
                if stmt.startswith("ALTER TABLE sessions ADD COLUMN profile_id") and "profile_id" in cols:
                    continue
                conn.execute(stmt)
            conn.execute("UPDATE meta SET value='2' WHERE key='schema_version'")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    @property
    def schema_version(self) -> int:
        return int(self.get_meta("schema_version") or 1)

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    # ──────────────────────────────────────────────────────────────────────
    # meta / settings
    # ──────────────────────────────────────────────────────────────────────

    def get_meta(self, key: str) -> Optional[str]:
        with self._lock:
            row = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return None if row is None else row["value"]

    def set_meta(self, key: str, value: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return default

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)),
            )

    def delete_setting(self, key: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM settings WHERE key=?", (key,))

    # ──────────────────────────────────────────────────────────────────────
    # Generic read access (used by database/statistics.py and exporters)
    # ──────────────────────────────────────────────────────────────────────

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        """Run a read-only query and return all rows."""
        if not sql.lstrip().upper().startswith(("SELECT", "WITH")):
            raise ValueError("query() is for SELECT statements only")
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def execute(self, sql: str, params: tuple = ()) -> int:
        """Run one write statement in its own transaction; returns lastrowid / rowcount."""
        with self._lock, self._conn:
            cur = self._conn.execute(sql, params)
            return int(cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else cur.rowcount)

    def transaction(self):
        """``with db.transaction() as conn:`` – several writes, all or nothing."""
        db = self

        class _Tx:
            def __enter__(self_inner):
                db._lock.acquire()
                db._conn.execute("BEGIN")
                return db._conn

            def __exit__(self_inner, exc_type, *_):
                try:
                    db._conn.execute("ROLLBACK" if exc_type else "COMMIT")
                finally:
                    db._lock.release()
                return False

        return _Tx()

    # ──────────────────────────────────────────────────────────────────────
    # Sessions
    # ──────────────────────────────────────────────────────────────────────

    def create_session(self, started_ts: float, detector: str = "",
                       profile_id: Optional[int] = None) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO sessions(started_at, started_ts, detector, profile_id) VALUES(?, ?, ?, ?)",
                (fmt_local(started_ts), started_ts, detector, profile_id),
            )
            return int(cur.lastrowid)

    def save_session_progress(
        self,
        session_id: int,
        stats: SessionStats,
        samples: Iterable[tuple] = (),
        blinks: Iterable[tuple] = (),
        breaks: Iterable[tuple] = (),
        detector: Optional[str] = None,
    ) -> None:
        """
        Atomically update the session summary and append buffered raw rows.

        samples: (ts, distance_cm|None, bpm|None, present:int)
        blinks : (ts, duration_ms)
        breaks : (started_ts, ended_ts, duration_secs, outcome)
        """
        with self._lock, self._conn:
            self._conn.execute(
                """UPDATE sessions SET
                       ended_at=?, ended_ts=?, active_secs=?, away_secs=?, break_secs=?,
                       total_blinks=?, long_closures=?, avg_bpm=?, avg_distance_cm=?,
                       breaks_completed=?, breaks_skipped=?,
                       detector=COALESCE(?, detector)
                   WHERE id=?""",
                (
                    fmt_local(stats.ended_at_wall), stats.ended_at_wall,
                    stats.active_secs, stats.away_secs, stats.break_secs,
                    stats.total_blinks, stats.long_closures, stats.avg_bpm,
                    stats.avg_distance_cm, stats.breaks_completed, stats.breaks_skipped,
                    detector, session_id,
                ),
            )
            self._conn.executemany(
                "INSERT INTO samples(session_id, ts, distance_cm, bpm, present) VALUES(?,?,?,?,?)",
                [(session_id, *row) for row in samples],
            )
            self._conn.executemany(
                "INSERT INTO blinks(session_id, ts, duration_ms) VALUES(?,?,?)",
                [(session_id, *row) for row in blinks],
            )
            self._conn.executemany(
                "INSERT INTO breaks(session_id, started_ts, ended_ts, duration_secs, outcome) "
                "VALUES(?,?,?,?,?)",
                [(session_id, *row) for row in breaks],
            )

    def delete_session(self, session_id: int) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))

    def delete_history(self, keep_session_id: Optional[int] = None,
                       profile_id: Optional[int] = None) -> int:
        """Delete sessions (and raw rows) except ``keep_session_id``.
        With ``profile_id`` only that profile's sessions are affected."""
        with self._lock, self._conn:
            if profile_id is None:
                cur = self._conn.execute("DELETE FROM sessions WHERE id IS NOT ?", (keep_session_id,))
            else:
                cur = self._conn.execute(
                    "DELETE FROM sessions WHERE id IS NOT ? AND profile_id = ?",
                    (keep_session_id, profile_id))
            return cur.rowcount

    def discard_if_empty(self, session_id: int, min_seconds: float = 1.0) -> bool:
        """Remove a session that recorded (almost) nothing, e.g. instant quit."""
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT active_secs + away_secs + break_secs AS d FROM sessions WHERE id=?",
                (session_id,),
            ).fetchone()
            if row is not None and (row["d"] or 0) < min_seconds:
                self._conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
                return True
        return False

    def list_sessions(self, limit: Optional[int] = None,
                      profile_id: Optional[int] = None) -> list[dict]:
        """Sessions oldest → newest, as dicts with S4-compatible keys."""
        where = "" if profile_id is None else " WHERE profile_id = ?"
        params: tuple = () if profile_id is None else (profile_id,)
        sql = f"SELECT * FROM sessions{where} ORDER BY started_ts ASC"
        if limit:
            sql = (f"SELECT * FROM (SELECT * FROM sessions{where} ORDER BY started_ts DESC LIMIT ?) "
                   "ORDER BY started_ts ASC")
            params = params + (int(limit),)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._session_row_to_dict(r) for r in rows]

    @staticmethod
    def _session_row_to_dict(r: sqlite3.Row) -> dict:
        duration = (r["active_secs"] or 0) + (r["away_secs"] or 0) + (r["break_secs"] or 0)
        return {
            "id": r["id"],
            "session_id": r["started_at"],
            "start_time": r["started_at"],
            "end_time": r["ended_at"] or "",
            "duration_secs": round(duration, 1),
            "active_secs": r["active_secs"],
            "away_secs": r["away_secs"],
            "break_secs": r["break_secs"],
            "avg_distance_cm": r["avg_distance_cm"],
            "avg_bpm": r["avg_bpm"],
            "breaks_taken": r["breaks_completed"],
            "breaks_skipped": r["breaks_skipped"],
            "total_blinks": r["total_blinks"],
            "long_closures": r["long_closures"],
            "detector": r["detector"],
            "source": r["source"],
            "legacy_unreliable": bool(r["legacy_unreliable"]),
        }

    def count_rows(self, table: str, session_id: Optional[int] = None) -> int:
        if table not in {"sessions", "samples", "blinks", "breaks"}:
            raise ValueError(table)
        sql = f"SELECT COUNT(*) FROM {table}"
        params: tuple = ()
        if session_id is not None and table != "sessions":
            sql += " WHERE session_id=?"
            params = (session_id,)
        with self._lock:
            return int(self._conn.execute(sql, params).fetchone()[0])

    def list_breaks(self, session_id: int) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM breaks WHERE session_id=? ORDER BY started_ts", (session_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    # ──────────────────────────────────────────────────────────────────────
    # Legacy import (used by json_migration)
    # ──────────────────────────────────────────────────────────────────────

    def import_legacy_sessions(self, rows: list[dict], meta_flag: tuple[str, str]) -> int:
        """
        Insert S4 sessions and set the migration flag in ONE transaction, so
        the import is all-or-nothing and never runs twice.
        """
        inserted = 0
        with self._lock, self._conn:
            for row in rows:
                exists = self._conn.execute(
                    "SELECT 1 FROM sessions WHERE source='s4_import' AND started_at=?",
                    (row["started_at"],),
                ).fetchone()
                if exists:
                    continue
                self._conn.execute(
                    """INSERT INTO sessions(started_at, started_ts, ended_at, ended_ts,
                           active_secs, total_blinks, avg_bpm, avg_distance_cm,
                           breaks_completed, detector, source, legacy_unreliable, legacy_json)
                       VALUES(?,?,?,?,?,?,?,?,?,?,'s4_import',1,?)""",
                    (
                        row["started_at"], row["started_ts"], row["ended_at"], row["ended_ts"],
                        row["active_secs"], None, row["avg_bpm"], row["avg_distance_cm"],
                        row["breaks_completed"], "haar (S4)", row["legacy_json"],
                    ),
                )
                inserted += 1
            self._conn.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                meta_flag,
            )
        return inserted
