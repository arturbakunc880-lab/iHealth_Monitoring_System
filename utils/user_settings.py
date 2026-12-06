"""
utils/user_settings.py
──────────────────────
User preferences edited on the Settings and Profiles screens, persisted in
the database ``settings`` table and applied to the live configuration.

Thresholds are applied to the shared ``AppConfig`` dataclasses that the
running features read on every update, so changes take effect immediately
without restarting monitoring.
"""

from __future__ import annotations

import getpass
import logging
import os
from dataclasses import asdict, dataclass, field, fields
from typing import Optional

from utils.config import AppConfig

log = logging.getLogger("iHealth.settings")

SETTINGS_KEY = "user_settings"


def _default_name() -> str:
    try:
        name = os.environ.get("USERNAME") or getpass.getuser()
    except Exception:
        name = ""
    return (name or "").strip().split(".")[0].title()


@dataclass
class UserSettings:
    # Appearance
    theme: str = "dark"                    # dark | light | system
    reduce_motion: bool = False
    # Profile (single local profile until Phase 5)
    display_name: str = field(default_factory=_default_name)
    avatar_color: str = "teal"
    # Camera
    camera_index: int = 0
    mirror_preview: bool = True
    # Detection & breaks
    too_close_cm: float = 40.0
    away_after_s: float = 5.0
    work_interval_min: float = 20.0
    break_duration_s: float = 20.0
    min_close_ms: float = 70.0
    max_close_ms: float = 600.0
    # In-app notifications
    notify_in_app: bool = True
    notify_breaks: bool = True
    notify_distance: bool = True
    distance_alert_after_s: float = 10.0
    # Recent exports (paths), newest first
    recent_exports: list = field(default_factory=list)

    LIMITS = {
        "too_close_cm": (25, 70), "away_after_s": (2, 60), "work_interval_min": (1, 120),
        "break_duration_s": (10, 120), "min_close_ms": (30, 200), "max_close_ms": (250, 1500),
        "distance_alert_after_s": (2, 120), "camera_index": (0, 9),
    }

    def clamp(self) -> "UserSettings":
        for name, (lo, hi) in self.LIMITS.items():
            value = getattr(self, name)
            try:
                value = type(getattr(UserSettings(), name))(value)
            except (TypeError, ValueError):
                value = getattr(UserSettings(), name)
            setattr(self, name, max(lo, min(hi, value)))
        if self.theme not in ("dark", "light", "system"):
            self.theme = "dark"
        if self.min_close_ms >= self.max_close_ms:
            self.min_close_ms, self.max_close_ms = 70.0, 600.0
        self.recent_exports = [str(p) for p in self.recent_exports][:5]
        return self

    # ── persistence ────────────────────────────────────────────────────────

    @staticmethod
    def key_for(profile_id: Optional[int]) -> str:
        return SETTINGS_KEY if profile_id is None else f"{SETTINGS_KEY}:{profile_id}"

    @classmethod
    def load(cls, db, profile_id: Optional[int] = None) -> "UserSettings":
        data = {}
        if db is not None:
            try:
                data = db.get_setting(cls.key_for(profile_id), {}) or {}
            except Exception as exc:
                log.warning("Could not load settings: %s", exc)
        known = {f.name for f in fields(cls)}
        obj = cls(**{k: v for k, v in data.items() if k in known})
        obj._profile_id = profile_id
        return obj.clamp()

    def save(self, db) -> Optional[str]:
        """Persist; returns an error message or None."""
        self.clamp()
        if db is None:
            return "Settings cannot be saved (no database)."
        try:
            db.set_setting(self.key_for(getattr(self, "_profile_id", None)), asdict(self))
            return None
        except Exception as exc:
            log.error("Could not save settings: %s", exc)
            return f"Settings could not be saved: {exc}"

    # ── application to the running app ─────────────────────────────────────

    def apply_to(self, config: AppConfig) -> None:
        config.distance.too_close_cm = float(self.too_close_cm)
        config.presence.away_after_seconds = float(self.away_after_s)
        config.breaks.work_interval_seconds = float(self.work_interval_min) * 60.0
        config.breaks.break_duration_seconds = float(self.break_duration_s)
        config.blink.min_close_duration = float(self.min_close_ms) / 1000.0
        config.blink.max_close_duration = float(self.max_close_ms) / 1000.0
        config.camera.camera_index = int(self.camera_index)

    @property
    def initials(self) -> str:
        parts = [p for p in self.display_name.replace("-", " ").split() if p]
        if not parts:
            return "U"
        return (parts[0][0] + (parts[1][0] if len(parts) > 1 else "")).upper()
