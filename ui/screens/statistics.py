"""
ui/screens/statistics.py
────────────────────────
Analytics: Day (hourly) / Week / Month (daily) views with date navigation,
period summary, screen-time, blink-rate, distance and break charts, and the
session history table.  All numbers come from the database.
"""

from __future__ import annotations

from datetime import date, timedelta

from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.widget import Widget

from database.statistics import (daily_stats, day_range_ts, fmt_duration, hourly_stats,
                                 period_summary, sessions_between)
from ui.charts import Chart, make_series
from ui.components import (AppButton, Badge, Card, Divider, EmptyState, IconButton,
                           SegmentedControl, StatCard, Text, TextHug)
from ui.screens.base import AppScreen, ResponsiveGrid, card_title

PERIOD_DAYS = {"day": 1, "week": 7, "month": 30}


def _minutes_fmt(v: float) -> str:
    return f"{v:.0f} min"


def _hours_fmt(v: float) -> str:
    return f"{round(v, 1):g} h"


class SessionTable(Card):
    COLS = [("Started", 1.5), ("Screen time", 1), ("Away", 0.8), ("Blink rate", 0.9),
            ("Distance", 0.9), ("Blinks", 0.8), ("Breaks", 1.0)]

    def __init__(self, **kwargs):
        super().__init__(spacing=dp(4), size_hint_y=None, **kwargs)
        self.bind(minimum_height=self.setter("height"))
        self.add_widget(card_title("Session history", "Sessions that started in this period"))
        head = BoxLayout(size_hint_y=None, height=dp(30))
        for name, w in self.COLS:
            head.add_widget(Text(text=name.upper(), role="overline", tone="faint", wrap=False,
                                 size_hint_x=w))
        self.add_widget(head)
        self.add_widget(Divider())
        self.rows = GridLayout(cols=1, size_hint_y=None, spacing=0)
        self.rows.bind(minimum_height=self.rows.setter("height"))
        self.add_widget(self.rows)

    def set_sessions(self, sessions: list[dict], current_id):
        self.rows.clear_widgets()
        if not sessions:
            empty = EmptyState(icon="history", title="No sessions in this period",
                               text="Monitoring sessions will be listed here.",
                               size_hint_y=None, height=dp(170))
            self.rows.add_widget(empty)
            return
        for s in reversed(sessions[-60:]):
            row = BoxLayout(size_hint_y=None, height=dp(44))
            start = s["start_time"][5:16].replace("-", "/")
            label = start + ("  · now" if s["id"] == current_id else "")
            legacy = s["source"] == "s4_import"
            cells = [
                label + ("  · S4" if legacy else ""),
                fmt_duration(s["active_secs"] or 0),
                fmt_duration(s["away_secs"] or 0),
                "—" if s["avg_bpm"] is None or legacy else f"{s['avg_bpm']:.1f} / min",
                "—" if s["avg_distance_cm"] is None else f"{s['avg_distance_cm']:.0f} cm",
                "—" if s["total_blinks"] is None else str(s["total_blinks"]),
                f"{s['breaks_taken']} done · {s['breaks_skipped']} skipped",
            ]
            for (name, w), text in zip(self.COLS, cells):
                row.add_widget(Text(text=text, role="small", wrap=False, size_hint_x=w,
                                    tone="muted" if name != "Started" else "text"))
            self.rows.add_widget(row)
            self.rows.add_widget(Divider())


class StatisticsScreen(AppScreen):
    def __init__(self, **kwargs):
        super().__init__(name="statistics", title="Statistics", nav_icon="chart-column",
                         subtitle="Trends from your recorded sessions", **kwargs)

    def build(self):
        c = self.content
        self.period = "week"
        self.anchor = date.today()

        bar = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(10))
        self.seg = SegmentedControl(options=[("day", "Day"), ("week", "Week"), ("month", "Month")],
                                    value="week")
        self.seg.bind(on_select=lambda _w, v: self._set_period(v))
        bar.add_widget(self.seg)
        bar.add_widget(Widget())
        self.prev = IconButton(icon="chevron-left", variant="secondary", tip="Previous period")
        self.prev.bind(on_release=lambda *_: self._shift(-1))
        self.range_label = TextHug(text="", role="h3", pos_hint={"center_y": 0.5})
        self.next = IconButton(icon="chevron-right", variant="secondary", tip="Next period")
        self.next.bind(on_release=lambda *_: self._shift(1))
        self.today_btn = AppButton(text="Today", variant="ghost", compact=True,
                                   pos_hint={"center_y": 0.5})
        self.today_btn.bind(on_release=lambda *_: self._go_today())
        for w in (self.prev, self.range_label, self.next, self.today_btn):
            bar.add_widget(w)
        c.add_widget(bar)

        self.summary = ResponsiveGrid(breakpoints=[(0, 2), (900, 4)], row_height=dp(148))
        self.s_time = StatCard(title="Screen time", icon="monitor", tone="info")
        self.s_bpm = StatCard(title="Average blink rate", icon="eye", unit="/ min", tone="violet",
                              fmt="{:.1f}")
        self.s_dist = StatCard(title="Average distance", icon="ruler", unit="cm")
        self.s_breaks = StatCard(title="Break compliance", icon="coffee", unit="%", tone="warning")
        for w in (self.s_time, self.s_bpm, self.s_dist, self.s_breaks):
            self.summary.add_widget(w)
        c.add_widget(self.summary)

        charts = ResponsiveGrid(breakpoints=[(0, 1), (900, 2)], row_height=dp(300))
        self.ch_time, self.ch_bpm, self.ch_dist, self.ch_breaks = (
            Chart(y_fmt=_minutes_fmt), Chart(y_fmt=lambda v: f"{v:.0f}"),
            Chart(y_fmt=lambda v: f"{v:.0f}"), Chart(stacked=True, y_fmt=lambda v: f"{v:.0f}"))
        legend = BoxLayout(size_hint_x=None, width=dp(190), spacing=dp(6))
        legend.add_widget(Badge(text="Completed", tone="success"))
        legend.add_widget(Badge(text="Skipped", tone="warning"))
        for title, caption, chart, right in (
            ("Screen time", "Active time in front of the screen", self.ch_time, None),
            ("Blink rate", "Average blinks per minute", self.ch_bpm, None),
            ("Screen distance", "Average distance in cm", self.ch_dist, None),
            ("Breaks", "20-20-20 breaks", self.ch_breaks, legend),
        ):
            card = Card(spacing=dp(8))
            card.add_widget(card_title(title, caption, right=right))
            card.add_widget(chart)
            charts.add_widget(card)
        c.add_widget(charts)

        self.table = SessionTable()
        c.add_widget(self.table)

    # ── period handling ────────────────────────────────────────────────────

    def _set_period(self, period):
        self.period = period
        self._safe_refresh()

    def _shift(self, direction):
        days = PERIOD_DAYS[self.period]
        new = self.anchor + timedelta(days=direction * days)
        self.anchor = min(new, date.today())
        self._safe_refresh()

    def _go_today(self):
        self.anchor = date.today()
        self._safe_refresh()

    def _range(self):
        days = PERIOD_DAYS[self.period]
        first = self.anchor - timedelta(days=days - 1)
        return first, days

    # ── data ───────────────────────────────────────────────────────────────

    def refresh_data(self):
        db = self.app.db
        if db is None:
            return
        self.app.session.flush()
        first, days = self._range()
        start, end = day_range_ts(first, days)
        self.next.disabled = self.anchor >= date.today()
        self.today_btn.opacity = 0 if self.anchor >= date.today() else 1
        if days == 1:
            self.range_label.text = first.strftime("%A, %d %B %Y")
        else:
            last = first + timedelta(days=days - 1)
            self.range_label.text = f"{first.strftime('%d %b')} – {last.strftime('%d %b %Y')}"

        agg = period_summary(db, start, end, self.app.profile.id)
        self.s_time.set_value(None, text=fmt_duration(agg.active_secs))
        self.s_time.caption = f"{agg.sessions} session(s) · {fmt_duration(agg.away_secs)} away"
        self.s_bpm.set_value(agg.avg_bpm)
        self.s_bpm.caption = "Weighted by screen time" if agg.avg_bpm else "No blink data"
        self.s_dist.set_value(agg.avg_distance_cm)
        self.s_dist.caption = "Weighted by screen time" if agg.avg_distance_cm else "No distance data"
        comp = agg.break_compliance
        self.s_breaks.set_value(None if comp is None else comp * 100)
        self.s_breaks.caption = f"{agg.breaks_completed} completed · {agg.breaks_skipped} skipped"
        self.s_breaks.progress = comp if comp is not None else 0.0

        tc = self.app.config_obj.distance.too_close_cm
        if days == 1:
            hours = hourly_stats(db, first, profile_id=self.app.profile.id)
            labels = [f"{h.hour:02d}" for h in hours]
            self.ch_time.y_fmt = _minutes_fmt
            self.ch_time.labels = labels
            self.ch_time.series = [make_series("Screen time", [h.active_minutes for h in hours], "info")]
            self.ch_bpm.labels = labels
            self.ch_bpm.series = [make_series("Blink rate", [h.avg_bpm for h in hours], "violet", "line")]
            self.ch_dist.labels = labels
            self.ch_dist.series = [make_series("Distance", [h.avg_distance_cm for h in hours], "accent", "line")]
            self.ch_breaks.labels = labels
            self.ch_breaks.series = [make_series("Completed", [h.breaks_completed for h in hours], "success"),
                                     make_series("Skipped", [h.breaks_skipped for h in hours], "warning")]
        else:
            ds = daily_stats(db, first, days, self.app.profile.id)
            labels = [d.day.strftime("%a %d") if days <= 7 else d.day.strftime("%d") for d in ds]
            self.ch_time.y_fmt = _hours_fmt
            self.ch_time.labels = labels
            self.ch_time.series = [make_series("Screen time", [d.active_secs / 3600 for d in ds], "info")]
            self.ch_bpm.labels = labels
            self.ch_bpm.series = [make_series("Blink rate", [d.avg_bpm for d in ds], "violet", "line")]
            self.ch_dist.labels = labels
            self.ch_dist.series = [make_series("Distance", [d.avg_distance_cm for d in ds], "accent", "line")]
            self.ch_breaks.labels = labels
            self.ch_breaks.series = [make_series("Completed", [d.breaks_completed for d in ds], "success"),
                                     make_series("Skipped", [d.breaks_skipped for d in ds], "warning")]
        self.ch_dist.threshold = (tc, "danger", f"{tc:.0f} cm")
        self.table.set_sessions(sessions_between(db, start, end, self.app.profile.id), self.app.session.session_id)
