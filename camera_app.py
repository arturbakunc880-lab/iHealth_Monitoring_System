"""
camera_app.py
─────────────
iHealth S5 application: wires storage, monitoring and the redesigned UI.

Threads
───────
  CameraWorker thread : capture → detect → MonitoringSession → overlay → RGB frame
  Kivy main thread    : two clock callbacks
      _frame_tick (30 Hz) – upload the newest frame into ONE reused texture
                             (only while a screen showing video is visible)
      _state_tick (4 Hz)  – header, sidebar, visible screen, notifications,
                             break overlay
  Export thread       : CSV export (Reports screen), results posted back via Clock

Kivy widgets are only touched on the main thread.  The worker publishes an
immutable FramePacket; the UI reads it.

Accounts: there is no login screen.  The app opens directly into the last
used local profile (a default "user" profile is created on first start);
every profile has its own data.

Keyboard shortcuts (S4 preserved): D distance view · B blink view ·
S skip break · Q quit · Ctrl+1…9 navigate.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Callable, Optional

from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics.texture import Texture
from kivy.properties import ObjectProperty
from kivy.uix.behaviors.focus import FocusBehavior
from kivy.uix.floatlayout import FloatLayout

from core.camera_worker import CameraWorker, FramePacket
from core.monitoring_session import MonitoringSession
from database.database_manager import DatabaseManager
from database.json_migration import migrate_legacy_stats
from features.accounts import AccountService
from utils.camera_manager import CameraStatus
from utils.config import AppConfig
from utils.paths import LEGACY_STATS_FILE, PROJECT_ROOT, backups_dir, database_path
from utils.user_settings import UserSettings

from ui.theme import ThemeManager, register_fonts

log = logging.getLogger("iHealth.app")

Window.size = (1280, 800)
Window.minimum_width = 980
Window.minimum_height = 640

FRAME_FPS = 30
STATE_HZ = 4
DISTANCE_ALERT_COOLDOWN = 120.0
VIDEO_SCREENS = ("live", "overview")


class iHealthApp(App):
    frame_texture = ObjectProperty(None, allownone=True)

    # ──────────────────────────────────────────────────────────────────────
    # Build: storage, then the main app
    # ──────────────────────────────────────────────────────────────────────

    def build(self):
        self.title = "iHealth"
        self.icon = str(PROJECT_ROOT / "assets" / "icon" / "ihealth.png")
        register_fonts()
        self.theme = ThemeManager()
        self.profile = None
        self.session: Optional[MonitoringSession] = None
        self.worker: Optional[CameraWorker] = None
        self.shell = None
        self.notifications: list[dict] = []
        self._events: list = []
        self._startup: list[tuple[str, str, str]] = []
        self.root_layout = FloatLayout()
        self.theme.bind(bg=lambda *_: self._apply_window_color())

        # Storage + one-time S4 import
        self.db: Optional[DatabaseManager] = None
        try:
            self.db = DatabaseManager(database_path())
            if self.db.recovery_message:
                self._startup.append(("Database recovered", self.db.recovery_message, "warning"))
            result = migrate_legacy_stats(self.db, LEGACY_STATS_FILE, backups_dir())
            log.info("S4 migration: %s - %s", result.status, result.message)
            if result.status == "migrated":
                self._startup.append(("S4 history imported", result.message, "success"))
            elif result.status == "failed":
                self._startup.append(("S4 history not imported", result.message, "warning"))
        except Exception as exc:
            log.exception("Database unavailable")
            self.db = None
            self._show_fatal(f"iHealth could not open its database:\n{exc}\n\nCheck that "
                             f"{database_path().parent} is writable, or set IHEALTH_DATA_DIR.")
            return self.root_layout

        self.accounts = AccountService(self.db)
        last_theme = self.db.get_meta("last_theme") or "dark"
        self.theme.apply(last_theme, animate=False)
        self._apply_window_color()
        profile, adopted = self.accounts.default_profile()
        Clock.schedule_once(lambda *_: self.start_main(profile, adopted=adopted), 0)
        return self.root_layout

    def _show_fatal(self, message: str):
        from kivy.uix.label import Label
        self.theme.apply("dark", animate=False)
        self._apply_window_color()
        self.root_layout.add_widget(Label(text=message, halign="center", font_size="15sp",
                                          text_size=(Window.width * 0.7, None)))

    # ── main app ───────────────────────────────────────────────────────────

    def start_main(self, profile, adopted: int = 0):
        """Load the profile's settings, start monitoring, show the app."""
        self.profile = profile
        self.config_obj = AppConfig()
        self.settings = UserSettings.load(self.db, profile.id)
        self.settings.apply_to(self.config_obj)
        self.theme.reduce_motion = self.settings.reduce_motion
        self.theme.apply(self.settings.theme, animate=False)
        self.db.set_meta("last_theme", self.settings.theme)

        self.session = MonitoringSession(self.db, self.config_obj, profile_id=profile.id)
        self.session.start()
        self.worker = CameraWorker(self.session)
        self.worker.mirror = self.settings.mirror_preview

        # UI (imported here: KV rules need app.theme to exist)
        from ui.screens.eye_health import EyeHealthScreen
        from ui.screens.live import LiveScreen
        from ui.screens.overview import OverviewScreen
        from ui.screens.reports import ReportsScreen
        from ui.screens.settings import SettingsScreen
        from ui.screens.statistics import StatisticsScreen
        from ui.shell import NAV, Shell

        self.notifications = []
        screens = {}
        for cls in (OverviewScreen, LiveScreen, EyeHealthScreen,
                    StatisticsScreen, ReportsScreen, SettingsScreen):
            scr = cls()
            screens[scr.name] = scr
        self.screens = screens
        self.nav_order = [n[0] for n in NAV]
        self.shell = Shell(screens)
        self.root_layout.clear_widgets()
        self.root_layout.add_widget(self.shell)

        # UI state for notifications
        self._last_packet: Optional[FramePacket] = None
        self._last_seq = -1
        self._was_break = False
        self._break_counts = (0, 0)
        self._break_overlay = None
        self._too_close_since: Optional[float] = None
        self._last_distance_alert = 0.0
        self._last_cam_status: Optional[CameraStatus] = None
        self._detector_error_shown = False
        self._detector_notice_shown: Optional[str] = None
        self._blink_cal_prompted = False
        self._last_cal_state = "idle"
        self._last_persist_error: Optional[str] = None

        Window.bind(on_key_down=self._on_key_down)
        self._events = [Clock.schedule_interval(self._frame_tick, 1.0 / FRAME_FPS),
                        Clock.schedule_interval(self._state_tick, 1.0 / STATE_HZ)]
        self.worker.start()

        notices = list(self._startup)
        self._startup = []
        if adopted:
            notices.append(("Earlier history loaded",
                            f"{adopted} earlier session(s) were added to your statistics.", "success"))
        notices.insert(0, ("Welcome", "Monitoring has started.", "accent"))
        for i, (title, msg, tone) in enumerate(notices):
            Clock.schedule_once(lambda *_, t=title, m=msg, tn=tone: self.notify(t, m, tn, duration=7),
                                0.6 + i * 0.5)

    def stop_main(self):
        """Stop monitoring (camera off) and tear down the signed-in UI."""
        Window.unbind(on_key_down=self._on_key_down)
        for ev in self._events:
            ev.cancel()
        self._events = []
        if getattr(self, "_break_overlay", None) is not None:
            self._break_overlay.dismiss()
            self._break_overlay = None
        try:
            if self.worker is not None:
                self.worker.stop()             # releases the camera
        finally:
            if self.session is not None:
                self.session.end()             # idempotent, final save
        self.worker = None
        self.session = None
        self.frame_texture = None
        self.shell = None

    def on_stop(self):
        """Single cleanup path for window close, Q and errors."""
        if self.session is not None or self.worker is not None:
            self.stop_main()
        if self.db is not None:
            self.db.close()

    # ──────────────────────────────────────────────────────────────────────
    # Services used by screens
    # ──────────────────────────────────────────────────────────────────────

    def navigate(self, name: str):
        if self.shell is not None:
            self.shell.navigate(name)

    def notify(self, title: str, message: str = "", tone: str = "info", icon_name: str = "",
               action_text: str = "", on_action: Optional[Callable] = None,
               duration: float = 5.0, remember: bool = True):
        if self.shell is None:
            return
        icons = {"success": "circle-check", "warning": "triangle-alert", "danger": "circle-alert",
                 "info": "info", "accent": "sparkles"}
        icon_name = icon_name or icons.get(tone, "info")
        if remember:
            self.notifications.append({"title": title, "message": message, "tone": tone,
                                       "icon": icon_name, "time": datetime.now()})
            del self.notifications[:-50]
            self.shell.notifications = list(self.notifications)
            self.shell.header.unread = True
        if self.settings.notify_in_app or tone == "danger":
            self.shell.toasts.show(title, message, tone, icon_name, duration, action_text, on_action)

    def set_view_mode(self, mode: str):
        self.worker.view_mode = mode
        live = self.screens.get("live")
        if live is not None:
            live.set_view(mode)

    def set_theme(self, preference: str):
        self.settings.theme = preference
        self.theme.apply(preference)
        self.save_settings()
        self.db.set_meta("last_theme", preference)
        sel = getattr(self.screens.get("settings"), "theme_select", None)
        if sel is not None and sel.value != preference:
            sel.value = preference

    def toggle_theme(self):
        self.set_theme("light" if self.theme.mode == "dark" else "dark")

    def apply_settings(self):
        self.settings.clamp()
        self.settings.apply_to(self.config_obj)
        if self.worker is not None:
            self.worker.mirror = self.settings.mirror_preview

    def save_settings(self):
        self.apply_settings()
        err = self.settings.save(self.db)
        if err:
            self.notify("Settings not saved", err, "danger")

    def _apply_window_color(self):
        Window.clearcolor = list(self.theme.bg)

    def status_summary(self, packet: FramePacket):
        """(tone, badge, headline, description) describing the current state."""
        s = packet.snapshot
        if packet.frame_rgb is None and packet.camera_status != CameraStatus.RUNNING:
            return ("danger", "No camera", "Camera unavailable",
                    packet.camera_message or "Waiting for the webcam…")
        if packet.source == "demo":
            return ("warning", "Demo video", "Recorded demo video",
                    "Measurements come from a prerecorded clip, not the live camera. Nothing is saved.")
        if packet.detector_error:
            return ("warning", "Limited", "Face detection unavailable", packet.detector_error)
        if s.break_active:
            return ("accent", "On break", "Time to rest your eyes",
                    "Look about 6 m (20 ft) away. Monitoring resumes automatically.")
        if s.calibration_state == "collecting":
            return ("info", "Calibrating", "Calibrating distance", "Hold still and look at the screen.")
        if not s.present:
            return ("neutral", "Away", "You're away from the screen",
                    "Screen time and the break timer are paused until you're back.")
        if s.too_close and s.distance_cm:
            return ("warning", "Too close", "You're sitting close to the screen",
                    f"About {s.distance_cm:.0f} cm — try moving back to roughly an arm's length.")
        m, sec = divmod(int(s.next_break_in), 60)
        if s.bpm is not None:
            desc = f"Blink rate {s.bpm:.1f} per minute · next break in {m:02d}:{sec:02d}"
        else:
            desc = f"Measuring your blink rate… · next break in {m:02d}:{sec:02d}"
        head = ("You're at a comfortable distance" if s.distance_cm else "Monitoring is active")
        return ("success", "Monitoring", head, desc)

    # ──────────────────────────────────────────────────────────────────────
    # Clock callbacks (main thread)
    # ──────────────────────────────────────────────────────────────────────

    def _frame_tick(self, _dt):
        if self.worker is None or self.shell is None:
            return
        packet = self.worker.latest_packet()
        if packet is None or packet.seq == self._last_seq:
            return
        self._last_seq = packet.seq
        if packet.frame_rgb is None or self.shell.current not in VIDEO_SCREENS:
            return
        frame = packet.frame_rgb
        h, w = frame.shape[:2]
        tex = self.frame_texture
        if tex is None or tex.size != (w, h):
            tex = Texture.create(size=(w, h), colorfmt="rgb")
            tex.flip_vertical()
            self.frame_texture = tex
        tex.blit_buffer(frame.tobytes(), colorfmt="rgb", bufferfmt="ubyte")
        screen = self.screens.get(self.shell.current)
        if hasattr(screen, "on_frame"):
            screen.on_frame()

    def _state_tick(self, _dt):
        if self.worker is None or self.shell is None:
            return
        packet = self.worker.latest_packet()
        if packet is None:
            return
        self._last_packet = packet
        s = packet.snapshot
        tone, badge, _h, _d = self.status_summary(packet)

        hd = self.shell.header
        hd.status_text, hd.status_tone, hd.status_pulse = badge, tone, tone == "success"
        sb = self.shell.sidebar
        sb.status_text, sb.status_tone = badge, tone
        total = s.active_secs + s.away_secs + s.break_secs
        hh, rem = divmod(int(total), 3600)
        mm, ss = divmod(rem, 60)
        sb.session_text = f"{hh}:{mm:02d}:{ss:02d}" if hh else f"{mm:02d}:{ss:02d}"
        interval = self.config_obj.breaks.work_interval_seconds
        if s.break_active:
            sb.next_break_text = f"Break · {s.break_remaining}s left"
            sb.break_progress = 1.0
        else:
            m, sec = divmod(int(s.next_break_in), 60)
            sb.next_break_text = f"Next break in {m:02d}:{sec:02d}" + ("" if s.present else " · paused")
            sb.break_progress = 1 - s.next_break_in / max(1, interval)

        screen = self.screens.get(self.shell.current)
        if screen is not None:
            try:
                screen.on_packet(packet)
            except Exception:
                log.exception("Screen update failed")

        self._handle_events(packet)

    def _handle_events(self, packet: FramePacket):
        s = packet.snapshot
        st = self.settings

        # Break overlay lifecycle + break notifications
        if s.break_active and not self._was_break:
            from ui.dialogs import BreakOverlay
            self._break_overlay = BreakOverlay(self.config_obj.breaks.break_duration_seconds)
            self._break_overlay.open()
        if s.break_active and self._break_overlay is not None:
            self._break_overlay.update(s.break_remaining)
        if not s.break_active and self._was_break:
            if self._break_overlay is not None:
                self._break_overlay.dismiss()
                self._break_overlay = None
            done, skipped = self._break_counts
            if st.notify_breaks:
                if s.breaks_completed > done:
                    self.notify("Break complete", "Nice work — your eyes thank you.", "success",
                                icon_name="coffee")
                elif s.breaks_skipped > skipped:
                    self.notify("Break skipped", "The next reminder is in "
                                f"{int(self.config_obj.breaks.work_interval_seconds // 60)} minutes.",
                                "warning", icon_name="skip-forward")
        self._was_break = s.break_active
        self._break_counts = (s.breaks_completed, s.breaks_skipped)

        # Sustained too-close warning (rate limited)
        now = time.monotonic()
        if s.too_close and not s.break_active:
            if self._too_close_since is None:
                self._too_close_since = now
            elif (st.notify_distance and now - self._too_close_since >= st.distance_alert_after_s
                  and now - self._last_distance_alert >= DISTANCE_ALERT_COOLDOWN):
                self._last_distance_alert = now
                self.notify("You're sitting close to the screen",
                            f"About {s.distance_cm:.0f} cm for a while — try moving back a little.",
                            "warning", icon_name="ruler")
        else:
            self._too_close_since = None

        # Camera status changes
        cam = packet.camera_status
        if cam != self._last_cam_status:
            if cam in (CameraStatus.UNAVAILABLE, CameraStatus.LOST):
                self.notify("Camera unavailable", packet.camera_message, "danger", icon_name="video-off",
                            duration=8)
            elif cam == CameraStatus.RUNNING and self._last_cam_status in (
                    CameraStatus.UNAVAILABLE, CameraStatus.LOST):
                self.notify("Camera connected", "Monitoring has resumed.", "success", icon_name="camera")
            self._last_cam_status = cam
        if packet.detector_error and not self._detector_error_shown:
            self._detector_error_shown = True
            self.notify("Face detection unavailable", packet.detector_error, "danger", duration=10)
        if packet.detector_notice and packet.detector_notice != self._detector_notice_shown:
            self._detector_notice_shown = packet.detector_notice
            self.notify("Basic eye detection in use", packet.detector_notice, "warning",
                        icon_name="triangle-alert", duration=12)

        # Phase 3: suggest the personal blink calibration once per run
        if (not self._blink_cal_prompted and s.landmark_mode and not s.blink_calibrated
                and packet.source == "live" and s.tracking_status == "tracking"):
            self._blink_cal_prompted = True
            from ui.dialogs import open_blink_calibration_dialog
            self.notify("Calibrate blink detection",
                        "Takes about 15 seconds and makes blink counting more accurate for you.",
                        "info", icon_name="eye", duration=12, action_text="Calibrate",
                        on_action=lambda *_: open_blink_calibration_dialog())

        # Calibration results
        if s.calibration_state != self._last_cal_state:
            if s.calibration_state == "done":
                self.notify("Calibration complete", s.calibration_message, "success", icon_name="crosshair")
            elif s.calibration_state == "failed":
                self.notify("Calibration failed", s.calibration_message, "warning", icon_name="crosshair",
                            duration=8)
            self._last_cal_state = s.calibration_state

        if s.persistence_error and s.persistence_error != self._last_persist_error:
            self.notify("Saving problem", s.persistence_error, "danger")
        self._last_persist_error = s.persistence_error

    # ──────────────────────────────────────────────────────────────────────
    # Keyboard
    # ──────────────────────────────────────────────────────────────────────

    def _typing(self) -> bool:
        try:
            return any(w is not None and getattr(w, "focus", False)
                       for w in FocusBehavior._keyboards.values())
        except Exception:
            return False

    def _on_key_down(self, _window, key, _scancode, codepoint, modifiers):
        if self._typing() or self.session is None:
            return False
        if "ctrl" in modifiers and codepoint and codepoint.isdigit():
            idx = int(codepoint) - 1
            if 0 <= idx < len(self.nav_order):
                self.navigate(self.nav_order[idx])
                return True
            return False
        ch = (codepoint or "").lower()
        if ch == "s":
            self.session.skip_break()
        elif ch == "d":
            self.set_view_mode("distance")
        elif ch == "b":
            self.set_view_mode("blink")
        elif ch == "q":
            self.stop()
        else:
            return False
        return True
