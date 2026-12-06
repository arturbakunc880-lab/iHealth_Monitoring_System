"""
ui/screens/overview.py
──────────────────────
Home screen: greeting, hero status panel, key metrics, recent activity and
quick actions.
All values come from the live MonitoringSession snapshot or the database.
"""

from __future__ import annotations

import time
from datetime import date, datetime

from kivy.metrics import dp
from kivy.uix.anchorlayout import AnchorLayout
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.widget import Widget

from database.statistics import aggregate_rows, day_start_ts, fmt_duration, recent_activity
from features.stats_tracker import format_hms
from ui.components import (AppButton, Badge, Card, EmptyState, IconChip,
                           ProgressRing, RoundedPreview, StatCard, Text, TextHug)
from ui.dialogs import open_calibration_dialog
from ui.screens.base import AppScreen, ResponsiveGrid, card_title


def greeting_for(hour: int) -> str:
    if hour < 5:
        return "Good evening"
    if hour < 12:
        return "Good morning"
    if hour < 18:
        return "Good afternoon"
    return "Good evening"


def time_ago(ts: float) -> str:
    delta = max(0, time.time() - ts)
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{int(delta // 60)} min ago"
    if delta < 86400:
        return f"{int(delta // 3600)} h ago"
    return datetime.fromtimestamp(ts).strftime("%d %b")


class ActivityRow(BoxLayout):
    def __init__(self, event: dict, **kwargs):
        super().__init__(size_hint_y=None, height=dp(56), spacing=dp(12), **kwargs)
        self.add_widget(IconChip(icon=event["icon"], tone=event["tone"], size_px=dp(34),
                                 pos_hint={"center_y": 0.5}))
        col = BoxLayout(orientation="vertical", spacing=dp(1), padding=[0, dp(8)])
        col.add_widget(Text(text=event["title"], role="h3", wrap=False))
        col.add_widget(Text(text=event["detail"], role="caption", tone="muted", wrap=False))
        self.add_widget(col)
        self.add_widget(TextHug(text=time_ago(event["ts"]), role="caption", tone="faint",
                                pos_hint={"center_y": 0.5}))


class OverviewScreen(AppScreen):
    def __init__(self, **kwargs):
        super().__init__(name="overview", title="Overview", nav_icon="layout-dashboard", **kwargs)

    # ── layout ─────────────────────────────────────────────────────────────

    def build(self):
        c = self.content

        # Greeting + quick actions
        top = BoxLayout(size_hint_y=None, height=dp(64), spacing=dp(12))
        col = BoxLayout(orientation="vertical", spacing=dp(4))
        self.greeting = Text(text="", role="h1", wrap=False)
        col.add_widget(self.greeting)
        col.add_widget(Text(text="Here's how your screen habits look right now.", role="small",
                            tone="muted", wrap=False))
        top.add_widget(col)
        self.actions = BoxLayout(size_hint_x=None, spacing=dp(10), padding=[0, dp(12)])
        self.actions.bind(minimum_width=self.actions.setter("width"))
        b_live = AppButton(text="Open live view", icon="scan-face", variant="primary")
        b_live.bind(on_release=lambda *_: self.app.navigate("live"))
        self.b_break = AppButton(text="Take a break", icon="coffee")
        self.b_break.bind(on_release=lambda *_: self.app.session.start_break_now())
        b_cal = AppButton(text="Calibrate", icon="ruler", variant="ghost")
        b_cal.bind(on_release=lambda *_: open_calibration_dialog())
        for b in (b_cal, self.b_break, b_live):
            self.actions.add_widget(b)
        top.add_widget(self.actions)
        c.add_widget(top)

        # Hero
        hero = Card(size_hint_y=None, height=dp(236), orientation="horizontal",
                    padding=dp(24), spacing=dp(28))
        ring_box = AnchorLayout(size_hint_x=None, width=dp(188))
        self.ring = ProgressRing(size_hint=(None, None), size=(dp(184), dp(184)), thickness=dp(12))
        inner = BoxLayout(orientation="vertical", size_hint=(None, None), size=(dp(150), dp(74)),
                          pos_hint={"center_x": 0.5, "center_y": 0.5})
        self.ring_value = TextHug(text="--:--", role="display", pos_hint={"center_x": 0.5})
        self.ring_caption = TextHug(text="until next break", role="caption", tone="muted",
                                    pos_hint={"center_x": 0.5})
        inner.add_widget(self.ring_value)
        inner.add_widget(self.ring_caption)
        self.ring.add_widget(inner)
        ring_box.add_widget(self.ring)
        hero.add_widget(ring_box)

        mid = BoxLayout(orientation="vertical", spacing=dp(10), padding=[0, dp(10)])
        self.status_badge = Badge(text="Starting", tone="neutral")
        mid.add_widget(self.status_badge)
        self.headline = Text(text="", role="h1")
        mid.add_widget(self.headline)
        self.description = Text(text="", role="small", tone="muted")
        mid.add_widget(self.description)
        mid.add_widget(Widget())
        minis = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(28))
        self.mini = {}
        for key, label in (("session", "SESSION"), ("screen", "SCREEN TIME"), ("away", "AWAY")):
            box = BoxLayout(orientation="vertical", size_hint_x=None, width=dp(110), spacing=dp(2))
            box.add_widget(Text(text=label, role="overline", tone="faint", wrap=False))
            val = Text(text="--", role="metric_sm", wrap=False)
            box.add_widget(val)
            self.mini[key] = val
            minis.add_widget(box)
        mid.add_widget(minis)
        hero.add_widget(mid)

        self.thumb_box = FloatLayout(size_hint_x=None, width=dp(250))
        self.thumb = RoundedPreview(fit="cover", radius=dp(14), size_hint=(1, 1),
                                    pos_hint={"x": 0, "y": 0})
        self.thumb_empty = EmptyState(icon="video-off", title="Camera off",
                                      text="Live preview appears here.", size_hint=(1, 1),
                                      pos_hint={"x": 0, "y": 0})
        self.thumb_badge = Badge(text="Live", tone="success", pulse=True,
                                 pos_hint={"x": 0.04, "top": 0.95})
        self.thumb_box.add_widget(self.thumb)
        self.thumb_box.add_widget(self.thumb_empty)
        self.thumb_box.add_widget(self.thumb_badge)
        hero.add_widget(self.thumb_box)
        self.hero = hero
        c.add_widget(hero)

        # Metrics
        self.grid = ResponsiveGrid(breakpoints=[(0, 2), (900, 4)], row_height=dp(148))
        self.c_dist = StatCard(title="Screen distance", icon="ruler", unit="cm")
        self.c_bpm = StatCard(title="Blink rate", icon="eye", unit="/ min", tone="violet", fmt="{:.1f}")
        self.c_time = StatCard(title="Screen time today", icon="monitor", tone="info")
        self.c_breaks = StatCard(title="Breaks today", icon="coffee", tone="warning")
        for w in (self.c_dist, self.c_bpm, self.c_time, self.c_breaks):
            self.grid.add_widget(w)
        c.add_widget(self.grid)

        # Recent activity
        self.bottom = ResponsiveGrid(breakpoints=[(0, 1)], row_height=dp(326))
        act = Card(spacing=dp(6))
        act.add_widget(card_title("Recent activity", "Sessions and breaks"))
        self.activity = BoxLayout(orientation="vertical", spacing=dp(2))
        act.add_widget(self.activity)
        self.bottom.add_widget(act)
        c.add_widget(self.bottom)
        self._today = None

    def on_content_width(self, width):
        self.thumb_box.width = dp(250) if width > dp(980) else 0
        self.thumb_box.opacity = 1 if width > dp(980) else 0
        self.actions.opacity = 1 if width > dp(760) else 0

    def on_frame(self):
        self.thumb.refresh()

    # ── data ───────────────────────────────────────────────────────────────

    def refresh_data(self):
        self.greeting.text = greeting_for(datetime.now().hour)
        db = self.app.db
        if db is None:
            self._today = None
            return
        start = day_start_ts(date.today())
        rows = [r for r in db.query("SELECT * FROM sessions WHERE started_ts >= ? AND profile_id = ?",
                                    (start, self.app.profile.id))
                if r["id"] != self.app.session.session_id]
        self._today = aggregate_rows(rows)
        self.activity.clear_widgets()
        events = recent_activity(db, limit=4, exclude_session_id=self.app.session.session_id,
                                 profile_id=self.app.profile.id)
        if not events:
            self.activity.add_widget(EmptyState(icon="history", title="No activity yet",
                                                text="Sessions and breaks will appear here."))
        for e in events:
            self.activity.add_widget(ActivityRow(e))
        self.activity.add_widget(Widget())

    def on_packet(self, packet):
        s = packet.snapshot
        cfg = self.app.config_obj
        interval = cfg.breaks.work_interval_seconds
        camera_ok = packet.frame_rgb is not None

        # Hero ring + status
        if s.break_active:
            self.ring.tone = "accent"
            self.ring.value = s.break_remaining / max(1, cfg.breaks.break_duration_seconds)
            self.ring_value.text = f"{s.break_remaining}s"
            self.ring_caption.text = "break remaining"
        else:
            self.ring.tone = "warning" if s.next_break_in < 60 else "accent"
            self.ring.value = 1 - s.next_break_in / max(1, interval)
            m, sec = divmod(int(s.next_break_in), 60)
            self.ring_value.text = f"{m:02d}:{sec:02d}"
            self.ring_caption.text = "until next break" if s.present else "paused while away"

        tone, badge, headline, desc = self.app.status_summary(packet)
        self.status_badge.text, self.status_badge.tone = badge, tone
        self.status_badge.pulse = tone == "success"
        self.headline.text, self.description.text = headline, desc
        self.mini["session"].text = format_hms(s.active_secs + s.away_secs + s.break_secs)
        self.mini["screen"].text = format_hms(s.active_secs)
        self.mini["away"].text = format_hms(s.away_secs)
        self.b_break.disabled = s.break_active

        # Thumbnail
        self.thumb.texture = self.app.frame_texture if camera_ok else None
        self.thumb_empty.opacity = 0 if camera_ok else 1
        self.thumb_badge.opacity = 1 if camera_ok else 0

        # Distance
        if s.distance_cm is None:
            self.c_dist.set_value(None)
            self.c_dist.caption, self.c_dist.caption_tone = (
                ("Not measured — face not visible" if camera_ok else "Camera unavailable"), "muted")
            self.c_dist.tone = "accent"
        else:
            self.c_dist.set_value(s.distance_cm)
            close = s.too_close
            near = s.distance_cm < cfg.distance.too_close_cm + 10
            self.c_dist.tone = "danger" if close else ("warning" if near else "accent")
            self.c_dist.caption = ("Too close — move back a little" if close else
                                   "A little close" if near else "Comfortable distance")
            self.c_dist.caption_tone = "danger" if close else ("warning" if near else "success")
            if not s.distance_calibrated:
                self.c_dist.caption += " · uncalibrated"

        # Blink rate
        if s.bpm is None:
            self.c_bpm.set_value(None)
            self.c_bpm.caption = (f"Measuring… {int(s.bpm_observed_secs)} of 15 s observed"
                                  if s.present and not s.break_active else "Paused")
        else:
            self.c_bpm.set_value(s.bpm)
            self.c_bpm.caption = f"Last 60 s · {s.total_blinks} blinks this session"
        self.c_bpm.caption_tone = "muted"

        # Today totals = finished sessions today (DB) + current live session
        t = self._today
        active = (t.active_secs if t else 0) + s.active_secs
        self.c_time.set_value(None, text=fmt_duration(active))
        self.c_time.caption = f"{t.sessions + 1 if t else 1} session(s) today"
        done = (t.breaks_completed if t else 0) + s.breaks_completed
        skipped = (t.breaks_skipped if t else 0) + s.breaks_skipped
        self.c_breaks.set_value(done)
        self.c_breaks.caption = f"{done} completed · {skipped} skipped"
        self.c_breaks.progress = done / (done + skipped) if (done + skipped) else 0.0
