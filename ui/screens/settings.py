"""
ui/screens/settings.py
──────────────────────
Appearance, camera, detection & break thresholds, calibration, notifications
and data management.  Every control is applied to the running app
immediately and persisted (utils/user_settings.py).
"""

from __future__ import annotations

import platform
import sys
from datetime import datetime

from kivy.metrics import dp

from ui.components import (AppButton, Badge, Card, Divider, Select, SettingRow, Stepper, Text,
                           ToggleSwitch, confirm_dialog)
from ui.dialogs import open_blink_calibration_dialog, open_calibration_dialog
from ui.screens.base import AppScreen, card_title
from ui.screens.reports import open_folder
from utils.paths import database_path, user_data_dir


class SettingsSection(Card):
    def __init__(self, title: str, caption: str = "", **kwargs):
        super().__init__(spacing=0, size_hint_y=None, padding=[dp(22), dp(18), dp(22), dp(8)], **kwargs)
        self.bind(minimum_height=self.setter("height"))
        head = card_title(title, caption)
        head.height += dp(8)
        self.add_widget(head)
        self._rows = 0

    def row(self, title: str, description: str, control) -> SettingRow:
        if self._rows:
            self.add_widget(Divider())
        r = SettingRow(title=title, description=description, control=control)
        self.add_widget(r)
        self._rows += 1
        return r


class SettingsScreen(AppScreen):
    def __init__(self, **kwargs):
        super().__init__(name="settings", title="Settings", nav_icon="settings",
                         subtitle="Preferences are saved automatically", **kwargs)

    def build(self):
        c = self.content
        s = self.app.settings
        c.padding = [dp(32), dp(8), dp(32), dp(40)]

        # Appearance
        sec = SettingsSection("Appearance", "Theme and motion")
        self.theme_select = Select(options=[("dark", "Dark"), ("light", "Light"), ("system", "Match Windows")],
                                   value=s.theme)
        self.theme_select.bind(on_select=lambda _w, v: self.app.set_theme(v))
        sec.row("Theme", "Dark and light themes are designed separately.", self.theme_select)
        motion = ToggleSwitch(active=s.reduce_motion)
        motion.bind(on_toggle=lambda _w, v: self._set("reduce_motion", v, apply_theme=True))
        sec.row("Reduce motion", "Turn off transitions and animated values.", motion)
        c.add_widget(sec)

        # Camera
        sec = SettingsSection("Camera", "Webcam used for monitoring")
        cam = Select(options=[(i, f"Camera {i}" + (" (default)" if i == 0 else "")) for i in range(4)],
                     value=s.camera_index)
        cam.bind(on_select=lambda _w, v: self._set_camera(v))
        sec.row("Camera", "Choose another webcam if you have more than one.", cam)
        mirror = ToggleSwitch(active=s.mirror_preview)
        mirror.bind(on_toggle=lambda _w, v: self._set_mirror(v))
        sec.row("Mirror preview", "Show the camera like a mirror (recommended).", mirror)
        reconnect = AppButton(text="Reconnect", icon="refresh-cw", compact=True)
        reconnect.bind(on_release=lambda *_: (self.app.worker.request_camera(),
                                              self.app.notify("Reconnecting camera…", "", "info")))
        sec.row("Reconnect camera", "Use after plugging in a webcam or closing another app using it.",
                reconnect)
        c.add_widget(sec)

        # Detection & breaks
        sec = SettingsSection("Detection & breaks", "Thresholds take effect immediately")
        sec.row("Too-close warning", "Warn when your face is closer than this.",
                self._stepper("too_close_cm", 25, 70, 1, "cm"))
        sec.row("Break interval", "Active screen time before a 20-20-20 break (20 min recommended).",
                self._stepper("work_interval_min", 1, 120, 1, "min"))
        sec.row("Break length", "How long each break lasts (20 s recommended).",
                self._stepper("break_duration_s", 10, 120, 5, "s"))
        sec.row("Away after", "No face for this long counts as away (not screen time).",
                self._stepper("away_after_s", 2, 60, 1, "s"))
        sec.row("Shortest blink", "Closures shorter than this are ignored as noise.",
                self._stepper("min_close_ms", 30, 200, 10, "ms"))
        sec.row("Longest blink", "Longer closures are counted as long eye closures.",
                self._stepper("max_close_ms", 250, 1500, 50, "ms"))
        c.add_widget(sec)

        # Calibration
        sec = SettingsSection("Distance calibration", "Improves distance accuracy for your face and camera")
        self.cal_status = Badge(text="—", tone="neutral")
        sec.row("Status", "", self.cal_status)
        cal = AppButton(text="Calibrate", icon="crosshair", variant="primary", compact=True)
        cal.bind(on_release=lambda *_: open_calibration_dialog())
        sec.row("Calibrate now", "Sit at a measured distance and hold still for two seconds.", cal)
        reset = AppButton(text="Reset", icon="refresh-cw", variant="ghost", compact=True)
        reset.bind(on_release=lambda *_: (self.app.session.reset_calibration(),
                                          self.app.notify("Calibration reset", "Using default values.", "info"),
                                          self._safe_refresh()))
        sec.row("Reset to defaults", "Return to the built-in S4 reference values.", reset)
        c.add_widget(sec)

        # Blink detection
        sec = SettingsSection("Blink detection", "Personal thresholds for counting blinks")
        self.blink_status = Badge(text="—", tone="neutral")
        sec.row("Blink calibration", "Learns your normal eye opening and how far your eyes close.",
                self.blink_status)
        bcal = AppButton(text="Calibrate blinks", icon="eye", variant="primary", compact=True)
        bcal.bind(on_release=lambda *_: open_blink_calibration_dialog())
        sec.row("Calibrate now", "About 15 seconds: look normally, then blink fully 3 times.", bcal)
        breset = AppButton(text="Reset", icon="refresh-cw", variant="ghost", compact=True)
        breset.bind(on_release=lambda *_: (self.app.session.reset_blink_calibration(),
                                           self.app.notify("Blink calibration reset",
                                                           "Thresholds are learned automatically again.",
                                                           "info"),
                                           self._safe_refresh()))
        sec.row("Reset blink calibration", "Go back to automatic learning.", breset)
        c.add_widget(sec)

        # Notifications
        sec = SettingsSection("Notifications", "In-app notifications never steal focus")
        for key, title, desc in (
            ("notify_in_app", "In-app notifications", "Show toasts in the corner of the window."),
            ("notify_breaks", "Break notifications", "Tell me when a break is completed or skipped."),
            ("notify_distance", "Distance warnings", "Warn when I sit too close for a while."),
        ):
            sw = ToggleSwitch(active=getattr(s, key))
            sw.bind(on_toggle=lambda _w, v, k=key: self._set(k, v))
            sec.row(title, desc, sw)
        sec.row("Warn after", "How long you must be too close before a warning appears.",
                self._stepper("distance_alert_after_s", 2, 120, 1, "s"))
        c.add_widget(sec)

        # Data
        sec = SettingsSection("Data", "Stored locally on this computer")
        self.db_path = Text(text=str(database_path()), role="caption", tone="muted",
                            size_hint_x=None, width=dp(360), halign="right")
        sec.row("Database", "SQLite database with all sessions and measurements.", self.db_path)
        open_btn = AppButton(text="Open folder", icon="folder-open", compact=True)
        open_btn.bind(on_release=lambda *_: open_folder(user_data_dir()))
        sec.row("Data folder", "Also contains the backup of your S4 history.", open_btn)
        exp = AppButton(text="Go to Reports", icon="arrow-right", variant="ghost", compact=True)
        exp.bind(on_release=lambda *_: self.app.navigate("reports"))
        sec.row("Export data", "CSV export of sessions, blinks, measurements and breaks.", exp)
        delete = AppButton(text="Delete history", icon="trash-2", variant="danger", compact=True)
        delete.bind(on_release=lambda *_: self._confirm_delete())
        sec.row("Delete history", "Remove all past sessions of this account. The current session is kept.", delete)
        c.add_widget(sec)

        # About
        sec = SettingsSection("About")
        self.about = Text(text="", role="caption", tone="muted", size_hint_x=None, width=dp(420),
                          halign="right")
        sec.row("iHealth S5", "Eye wellness monitor · not a medical device", self.about)
        c.add_widget(sec)

    def _stepper(self, key, lo, hi, step, unit):
        st = Stepper(value=getattr(self.app.settings, key), minimum=lo, maximum=hi, step=step, unit=unit)
        st.bind(on_change=lambda _w, v, k=key: self._set(k, v))
        return st

    def _set(self, key, value, apply_theme=False):
        setattr(self.app.settings, key, value)
        self.app.apply_settings()
        if apply_theme:
            self.app.theme.reduce_motion = bool(self.app.settings.reduce_motion)
        self.app.save_settings()

    def _set_camera(self, index):
        self._set("camera_index", int(index))
        self.app.worker.request_camera(int(index))
        self.app.notify("Switching camera", f"Opening camera {index}…", "info", icon_name="camera")

    def _set_mirror(self, value):
        self._set("mirror_preview", bool(value))
        self.app.worker.mirror = bool(value)

    def _confirm_delete(self):
        def do_delete():
            n = (self.app.db.delete_history(keep_session_id=self.app.session.session_id,
                                             profile_id=self.app.profile.id) if self.app.db else 0)
            self.app.notify("History deleted", f"{n} session(s) removed.", "success", icon_name="trash-2")

        confirm_dialog("Delete all history?",
                       "All past sessions, blinks, measurements and breaks will be permanently removed "
                       "from this computer. Your settings, calibration and the current session are kept.",
                       "Delete history", do_delete)

    def refresh_data(self):
        snap = self.app.session.snapshot()
        cal = self.app.session.distance.calibration
        if snap.distance_calibrated:
            self.cal_status.text = f"Calibrated at {cal.reference_distance_cm:.0f} cm"
            self.cal_status.tone = "success"
        else:
            self.cal_status.text = "Using defaults"
            self.cal_status.tone = "warning"
        self.about.text = (f"Detector: {self.app.worker.detector_name} · Python "
                           f"{sys.version.split()[0]} · {platform.system()} {platform.release()}")
        if self.app.worker.detector_notice:
            self.about.text += f"\n{self.app.worker.detector_notice}"
        if not snap.landmark_mode and self.app.worker.detector_name != "mediapipe":
            self.blink_status.text, self.blink_status.tone = "Basic detection only", "warning"
        elif snap.blink_calibrated:
            cal_b = self.app.session.blink_calibration
            when = datetime.fromtimestamp(cal_b.created_at).strftime("%d %b %Y") if cal_b and cal_b.created_at else ""
            self.blink_status.text, self.blink_status.tone = f"Calibrated {when}".strip(), "success"
        else:
            self.blink_status.text, self.blink_status.tone = "Not calibrated (auto)", "warning"
