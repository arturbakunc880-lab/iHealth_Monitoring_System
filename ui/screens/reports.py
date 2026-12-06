"""
ui/screens/reports.py
─────────────────────
Reporting period selection, a summary preview of real numbers for that
period, and CSV export (standard library only).
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from kivy.clock import Clock
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.widget import Widget

from database.statistics import fmt_duration, period_summary
from reports.csv_exporter import default_export_dir, export_csv, period_bounds
from ui.components import AppButton, Card, EmptyState, IconChip, SegmentedControl, Text
from ui.screens.base import AppScreen, ResponsiveGrid, SectionTitle, card_title

PERIOD_LABELS = {"today": "Today", "week": "Last 7 days", "month": "Last 30 days", "all": "All time"}


def open_folder(path: Path) -> None:
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))                       # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except OSError:
        pass


class ExportCard(Card):
    def __init__(self, icon_name, tone, title, text, button_text, on_press=None, **kwargs):
        super().__init__(spacing=dp(12), interactive=True, **kwargs)
        head = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(12))
        head.add_widget(IconChip(icon=icon_name, tone=tone, size_px=dp(44)))
        head.add_widget(Widget())
        self.add_widget(head)
        self.add_widget(Text(text=title, role="h2"))
        self.add_widget(Text(text=text, role="small", tone="muted"))
        self.add_widget(Widget())
        self.button = AppButton(text=button_text, icon="download", variant="primary")
        if on_press:
            self.button.bind(on_release=lambda *_: on_press())
        self.add_widget(self.button)


class ReportsScreen(AppScreen):
    def __init__(self, **kwargs):
        super().__init__(name="reports", title="Reports", nav_icon="file-text",
                         subtitle="Export your monitoring data", **kwargs)

    def build(self):
        c = self.content
        self.period = "week"
        seg = SegmentedControl(options=[(k, v) for k, v in PERIOD_LABELS.items()], value="week")
        seg.bind(on_select=lambda _w, v: self._set_period(v))
        c.add_widget(SectionTitle("Reporting period", "Choose what to include", right=seg))

        prev = Card(size_hint_y=None, height=dp(150), spacing=dp(14))
        head = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(38), spacing=dp(1))
        head.add_widget(Text(text="Summary", role="h3"))
        self.range_text = Text(text="", role="caption", tone="muted", wrap=False)
        head.add_widget(self.range_text)
        prev.add_widget(head)
        self.prev_grid = ResponsiveGrid(breakpoints=[(0, 3), (900, 6)], row_height=dp(56))
        self.values = {}
        for key, label in (("sessions", "SESSIONS"), ("time", "SCREEN TIME"), ("bpm", "BLINK RATE"),
                           ("dist", "DISTANCE"), ("breaks", "BREAKS"), ("blinks", "BLINKS")):
            box = BoxLayout(orientation="vertical", spacing=dp(2))
            box.add_widget(Text(text=label, role="overline", tone="faint", wrap=False))
            v = Text(text="—", role="metric_sm", wrap=False)
            box.add_widget(v)
            self.values[key] = v
            self.prev_grid.add_widget(box)
        prev.add_widget(self.prev_grid)
        prev.add_widget(Widget())
        c.add_widget(prev)

        c.add_widget(SectionTitle("Export", "Files are saved to your Documents folder"))
        exports = ResponsiveGrid(breakpoints=[(0, 1)], row_height=dp(220))
        self.csv_card = ExportCard(
            "sheet", "success", "CSV data export",
            "Sessions, daily summary, every blink, distance and blink-rate measurements and break "
            "records — five CSV files that open in Excel or Google Sheets.",
            "Export CSV", on_press=self._export_csv)
        exports.add_widget(self.csv_card)
        c.add_widget(exports)

        self.recent_card = Card(spacing=dp(6), size_hint_y=None, height=dp(240))
        self.recent_card.add_widget(card_title("Recent exports"))
        self.recent = BoxLayout(orientation="vertical", spacing=dp(4))
        self.recent_card.add_widget(self.recent)
        c.add_widget(self.recent_card)

    def _set_period(self, period):
        self.period = period
        self._safe_refresh()

    def refresh_data(self):
        db = self.app.db
        start, end, _label = period_bounds(self.period)
        if db is not None:
            self.app.session.flush()
            agg = period_summary(db, start, end, self.app.profile.id)
            v = self.values
            v["sessions"].text = str(agg.sessions)
            v["time"].text = fmt_duration(agg.active_secs)
            v["bpm"].text = "—" if agg.avg_bpm is None else f"{agg.avg_bpm:.1f}"
            v["dist"].text = "—" if agg.avg_distance_cm is None else f"{agg.avg_distance_cm:.0f} cm"
            v["breaks"].text = f"{agg.breaks_completed} / {agg.breaks_total}"
            v["blinks"].text = "—" if agg.blinks is None else f"{agg.blinks:,}"
        if self.period == "all":
            rng = "All recorded data"
        else:
            rng = (f"{datetime.fromtimestamp(start).strftime('%d %b %Y')} – "
                   f"{datetime.fromtimestamp(end - 1).strftime('%d %b %Y')}")
        self.range_text.text = rng
        self._render_recent()

    def _render_recent(self):
        self.recent.clear_widgets()
        paths = [Path(p) for p in self.app.settings.recent_exports]
        if not paths:
            self.recent.add_widget(EmptyState(icon="folder-open", title="No exports yet",
                                              text="Your exported reports will be listed here."))
            return
        for p in paths[:4]:
            row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(10))
            row.add_widget(IconChip(icon="folder-open", tone="neutral", size_px=dp(30),
                                    pos_hint={"center_y": 0.5}))
            row.add_widget(Text(text=p.name, role="small", wrap=False, pos_hint={"center_y": 0.5}))
            btn = AppButton(text="Open", variant="ghost", compact=True, pos_hint={"center_y": 0.5})
            btn.bind(on_release=lambda *_, path=p: open_folder(path))
            btn.disabled = not p.exists()
            row.add_widget(btn)
            self.recent.add_widget(row)
        self.recent.add_widget(Widget())

    def _export_csv(self):
        db = self.app.db
        if db is None:
            self.app.notify("Export unavailable", "The database could not be opened.", "danger")
            return
        self.app.session.flush()
        pid = self.app.profile.id
        start, end, label = period_bounds(self.period)
        self.csv_card.button.disabled = True
        self.csv_card.button.text = "Exporting…"

        def work():
            try:
                result = export_csv(db, start, end, default_export_dir(), label, pid)
                Clock.schedule_once(lambda *_: self._export_done(result, None), 0)
            except Exception as exc:                     # report on the UI thread
                Clock.schedule_once(lambda *_, e=exc: self._export_done(None, e), 0)

        threading.Thread(target=work, name="iHealth-export", daemon=True).start()

    def _export_done(self, result, error):
        self.csv_card.button.disabled = False
        self.csv_card.button.text = "Export CSV"
        if error is not None:
            self.app.notify("Export failed", str(error), "danger")
            return
        s = self.app.settings
        s.recent_exports = [str(result.folder)] + [p for p in s.recent_exports if p != str(result.folder)]
        self.app.save_settings()
        total = sum(result.rows.values())
        self.app.notify("CSV export ready", f"{len(result.files)} files · {total:,} rows saved to "
                        f"{result.folder}", "success", icon_name="sheet",
                        action_text="Open folder", on_action=lambda: open_folder(result.folder))
        self._render_recent()
