"""
ui/screens/eye_health.py
────────────────────────
Eye-health overview built from recorded blinks: frequency, average blink
duration, duration distribution, complete blinks, long closures and the
blink rate over time, plus general guidance.  Everything is labelled as a
non-medical estimate.
"""

from __future__ import annotations

from datetime import date, timedelta

from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.widget import Widget

from database.statistics import (blink_duration_stats, daily_stats, day_range_ts, hourly_stats,
                                 period_summary)
from ui.charts import Chart, make_series
from ui.components import Card, Icon, SegmentedControl, StatCard, Text
from ui.screens.base import AppScreen, ResponsiveGrid, SectionTitle, card_title

GUIDANCE = [
    ("eye", "Blink fully and often", "Screen work tends to reduce how often and how completely we blink."),
    ("timer", "Follow 20-20-20", "Every 20 minutes, look about 6 m (20 ft) away for 20 seconds."),
    ("ruler", "Keep your distance", "Roughly an arm's length from the screen is a common recommendation."),
    ("sun", "Balance the light", "Avoid strong glare or a very bright window behind the screen."),
]


class EyeHealthScreen(AppScreen):
    def __init__(self, **kwargs):
        super().__init__(name="eye_health", title="Eye Health", nav_icon="eye",
                         subtitle="Blink behaviour from your webcam — wellness estimates", **kwargs)

    def build(self):
        c = self.content
        self.period = "today"
        seg = SegmentedControl(options=[("today", "Today"), ("week", "Last 7 days")], value="today")
        seg.bind(on_select=lambda _w, v: self._set_period(v))
        c.add_widget(SectionTitle("Blink behaviour", "From blinks recorded by iHealth", right=seg))

        banner = Card(orientation="horizontal", size_hint_y=None, height=dp(58), padding=[dp(18), 0],
                      spacing=dp(12), flat=True)
        banner.add_widget(Icon(name="info", tone="info", pos_hint={"center_y": 0.5}))
        banner.add_widget(Text(text="These are wellness estimates from webcam observations, not a "
                                    "medical assessment. If you have eye discomfort, please consult "
                                    "an eye-care professional.", role="small", tone="muted",
                               pos_hint={"center_y": 0.5}))
        c.add_widget(banner)

        self.grid = ResponsiveGrid(breakpoints=[(0, 2), (900, 4)], row_height=dp(148))
        self.c_rate = StatCard(title="Blink frequency", icon="activity", unit="/ min", tone="violet",
                               fmt="{:.1f}")
        self.c_dur = StatCard(title="Average blink duration", icon="timer", unit="ms", tone="info")
        self.c_blinks = StatCard(title="Complete blinks", icon="check-check", tone="accent")
        self.c_long = StatCard(title="Long eye closures", icon="eye-off", tone="warning")
        for w in (self.c_rate, self.c_dur, self.c_blinks, self.c_long):
            self.grid.add_widget(w)
        c.add_widget(self.grid)

        charts = ResponsiveGrid(breakpoints=[(0, 1), (900, 2)], row_height=dp(310))
        hist = Card(spacing=dp(8))
        hist.add_widget(card_title("Blink duration", "How long each blink lasted"))
        self.hist = Chart(y_fmt=lambda v: f"{v:.0f}")
        hist.add_widget(self.hist)
        charts.add_widget(hist)
        rate = Card(spacing=dp(8))
        self.rate_title = card_title("Blink rate over time", "Average blinks per minute")
        rate.add_widget(self.rate_title)
        self.rate = Chart(y_fmt=lambda v: f"{v:.0f}", threshold=(12, "warning", "12 / min"))
        rate.add_widget(self.rate)
        charts.add_widget(rate)
        c.add_widget(charts)

        bottom = ResponsiveGrid(breakpoints=[(0, 1)], row_height=dp(290))
        guide = Card(spacing=dp(10))
        guide.add_widget(card_title("General guidance", "Simple habits for comfortable eyes"))
        for icon_name, title, text in GUIDANCE:
            row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(10))
            row.add_widget(Icon(name=icon_name, tone="accent", pos_hint={"top": 1}))
            col = BoxLayout(orientation="vertical")
            col.add_widget(Text(text=title, role="h3", wrap=False))
            col.add_widget(Text(text=text, role="caption", tone="muted"))
            row.add_widget(col)
            guide.add_widget(row)
        guide.add_widget(Widget())
        bottom.add_widget(guide)
        c.add_widget(bottom)

    def _set_period(self, period):
        self.period = period
        self._safe_refresh()

    def refresh_data(self):
        db = self.app.db
        if db is None:
            return
        today = date.today()
        if self.period == "today":
            start, end = day_range_ts(today, 1)
        else:
            start, end = day_range_ts(today - timedelta(days=6), 7)
        # Make sure the running session's latest blinks are included.
        self.app.session.flush()
        agg = period_summary(db, start, end, self.app.profile.id)
        dur = blink_duration_stats(db, start, end, self.app.profile.id)

        self.c_rate.set_value(agg.avg_bpm)
        self.c_rate.caption = ("Average while you were observed" if agg.avg_bpm is not None
                               else "Not enough observation yet")
        self.c_dur.set_value(dur.avg_ms)
        self.c_dur.caption = f"From {dur.count} recorded blinks" if dur.count else "No blinks recorded yet"
        self.c_blinks.set_value(agg.blinks if agg.blinks is not None else None)
        self.c_blinks.caption = "Open → closed → open, 70–600 ms"
        self.c_long.set_value(agg.long_closures)
        self.c_long.caption = "Closures longer than 600 ms"

        self.hist.labels = [label for label, _n in dur.bins]
        self.hist.series = [make_series("Blinks", [n for _l, n in dur.bins], "info")]

        if self.period == "today":
            hours = hourly_stats(db, today, profile_id=self.app.profile.id)
            used = [h for h in hours if h.avg_bpm is not None]
            first = min((h.hour for h in used), default=8)
            last = max((h.hour for h in used), default=18)
            first, last = min(first, 8), max(last, 18)
            sel = hours[first:last + 1]
            self.rate.labels = [f"{h.hour:02d}:00" for h in sel]
            self.rate.series = [make_series("Blink rate", [h.avg_bpm for h in sel], "violet", "line")]
        else:
            days = daily_stats(db, today - timedelta(days=6), 7, self.app.profile.id)
            self.rate.labels = [d.day.strftime("%a") for d in days]
            self.rate.series = [make_series("Blink rate", [d.avg_bpm for d in days], "violet", "line")]
