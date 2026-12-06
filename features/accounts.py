"""
features/accounts.py
────────────────────
The single hidden local profile that iHealth stores its data under.

There is no sign-in and no profile screen.  The database still keeps every
session, setting and calibration under a ``profile_id`` (schema v2), so on
start the app opens the remembered profile, else the first existing one,
else it creates a local "user" profile.  The first profile created adopts the
history recorded before profiles existed (S4 import and early S5 sessions),
plus the global settings and calibration.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

from database.database_manager import DatabaseManager

REMEMBER_KEY = "remember_profile_id"
DEFAULT_USERNAME = "user"


@dataclass
class Profile:
    id: int
    username: str
    display_name: str
    created_at: float


class AccountService:
    def __init__(self, db: DatabaseManager):
        self.db = db

    def list_profiles(self) -> list[Profile]:
        return [self._row(r) for r in self.db.query("SELECT * FROM profiles ORDER BY id")]

    def get(self, profile_id: int) -> Optional[Profile]:
        rows = self.db.query("SELECT * FROM profiles WHERE id = ?", (profile_id,))
        return self._row(rows[0]) if rows else None

    def count(self) -> int:
        return int(self.db.query("SELECT COUNT(*) AS n FROM profiles")[0]["n"])

    def create_profile(self, username: str = DEFAULT_USERNAME) -> tuple[Profile, int]:
        """Create a local profile.  Returns ``(profile, adopted_sessions)``."""
        first_profile = self.count() == 0
        adopted = 0
        now = time.time()
        with self.db.transaction() as conn:
            # The password/recovery columns are part of the stored schema but unused.
            cur = conn.execute(
                """INSERT INTO profiles(username, display_name, password_hash, password_salt,
                       iterations, recovery_hash, recovery_salt, created_at, last_login_at)
                   VALUES(?,?,'','',0,'','',?,?)""",
                (username, username.capitalize(), now, now))
            pid = int(cur.lastrowid)
            if first_profile:
                # Adopt history recorded before profiles existed.
                adopted = conn.execute(
                    "UPDATE sessions SET profile_id = ? WHERE profile_id IS NULL", (pid,)).rowcount
                for key in ("user_settings", "distance_calibration"):
                    conn.execute(
                        "INSERT OR IGNORE INTO settings(key, value) "
                        "SELECT ?, value FROM settings WHERE key = ?", (f"{key}:{pid}", key))
        return self.get(pid), adopted

    def remember(self, profile_id: int) -> None:
        self.db.set_meta(REMEMBER_KEY, str(profile_id))

    def remembered(self) -> Optional[Profile]:
        value = self.db.get_meta(REMEMBER_KEY)
        return self.get(int(value)) if value and value.isdigit() else None

    def default_profile(self) -> tuple[Profile, int]:
        """The profile the app opens.  Returns ``(profile, adopted_sessions)``."""
        profile = self.remembered()
        if profile is None:
            profiles = self.list_profiles()
            profile = profiles[0] if profiles else None
        adopted = 0
        if profile is None:
            profile, adopted = self.create_profile()
        self.remember(profile.id)
        return profile, adopted

    @staticmethod
    def _row(r) -> Profile:
        return Profile(r["id"], r["username"], r["display_name"], r["created_at"])
