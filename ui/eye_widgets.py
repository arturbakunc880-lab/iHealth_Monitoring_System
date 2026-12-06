"""
ui/eye_widgets.py
─────────────────
Live eye-tracking widgets for the Live Monitoring screen (Phase 3).

* :class:`OpennessGraph` — scrolling 8-second plot of combined eye openness
  with the personal "closed" and "reopen" thresholds and coloured markers for
  every detected event (complete blink, partial blink, long closure,
  rejected).  Gaps are drawn where nothing was measured, so an unavailable
  measurement is never shown as a value.
* :class:`EyeStatusTile` — one eye: state, openness %, raw EAR and a meter.

Both use the theme tokens, so light/dark switching works automatically.
"""

from __future__ import annotations

from kivy.app import App
from kivy.graphics import Color, Line, Rectangle, SmoothRoundedRectangle
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.widget import Widget

from ui.components import Card, IconChip, MeterBar, Text, TextHug

STATE_LABELS = {
    "open": ("Open", "success"),
    "partial": ("Partly closed", "warning"),
    "closed": ("Closed", "violet"),
    "unavailable": ("Not measured", "neutral"),
}
MARKER_TONES = {"complete": "violet", "partial": "warning", "long_closure": "info",
                "rejected": "danger"}


class OpennessGraph(Widget):
    SECONDS = 8.0
    Y_MIN, Y_MAX = -0.1, 1.2

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.trace: tuple = ()
        self.markers: tuple = ()
        self.closed = 0.30
        self.reopen = 0.75
        self.bind(pos=self.redraw, size=self.redraw)
        app = App.get_running_app()
        if app is not None and hasattr(app, "theme"):
            app.theme.bind(rev=self.redraw)

    def set_data(self, trace: tuple, markers: tuple, closed: float, reopen: float) -> None:
        self.trace, self.markers = trace, markers
        self.closed, self.reopen = closed, reopen
        self.redraw()

    def _y(self, v: float) -> float:
        v = max(self.Y_MIN, min(self.Y_MAX, v))
        return self.y + (v - self.Y_MIN) / (self.Y_MAX - self.Y_MIN) * self.height

    def _x(self, age: float) -> float:
        return self.right - (age / self.SECONDS) * self.width

    def redraw(self, *_):
        app = App.get_running_app()
        th = app.theme
        self.canvas.clear()
        with self.canvas:
            Color(*th.color("inset"))
            SmoothRoundedRectangle(pos=self.pos, size=self.size, radius=[dp(8)])
            # Threshold bands
            Color(*th.color("violet")[:3], 0.10)
            Rectangle(pos=(self.x, self._y(self.Y_MIN)), size=(self.width, self._y(self.closed) - self._y(self.Y_MIN)))
            Color(*th.color("violet")[:3], 0.55)
            Line(points=[self.x, self._y(self.closed), self.right, self._y(self.closed)],
                 width=dp(0.8), dash_length=dp(4), dash_offset=dp(3))
            Color(*th.color("faint"))
            Line(points=[self.x, self._y(self.reopen), self.right, self._y(self.reopen)],
                 width=dp(0.8), dash_length=dp(4), dash_offset=dp(3))
            # Event markers
            for age, kind in self.markers:
                if age > self.SECONDS:
                    continue
                Color(*th.tone(MARKER_TONES.get(kind, "muted"))[:3], 0.85)
                x = self._x(age)
                Line(points=[x, self.y + dp(3), x, self.top - dp(3)], width=dp(1.4))
            # Trace (broken where not measured)
            Color(*th.color("accent"))
            seg: list[float] = []
            for age, v in self.trace:
                if age > self.SECONDS:
                    continue
                if v is None:
                    if len(seg) >= 4:
                        Line(points=seg, width=dp(1.5))
                    seg = []
                    continue
                seg += [self._x(age), self._y(v)]
            if len(seg) >= 4:
                Line(points=seg, width=dp(1.5))


class EyeStatusTile(Card):
    """State, openness and EAR of one eye."""

    def __init__(self, title: str, **kwargs):
        super().__init__(orientation="vertical", padding=[dp(14), dp(10)], spacing=dp(4), **kwargs)
        top = BoxLayout(size_hint_y=None, height=dp(30), spacing=dp(10))
        self.chip = IconChip(icon="eye", tone="neutral", size_px=dp(30), pos_hint={"center_y": 0.5})
        top.add_widget(self.chip)
        col = BoxLayout(orientation="vertical")
        col.add_widget(Text(text=title, role="caption", tone="muted", wrap=False))
        self.state = Text(text="—", role="h3", wrap=False)
        col.add_widget(self.state)
        top.add_widget(col)
        self.pct = TextHug(text="", role="h3", pos_hint={"center_y": 0.5})
        top.add_widget(self.pct)
        self.add_widget(top)
        self.bar = MeterBar(tone="success", bar_height=dp(5))
        self.add_widget(self.bar)
        self.caption = Text(text="", role="caption", tone="faint", wrap=False)
        self.add_widget(self.caption)

    def show(self, state: str, openness, ear, landmark_mode: bool, fallback_text: str = "") -> None:
        if not landmark_mode:
            self.state.text = fallback_text or "—"
            self.chip.tone = "success" if fallback_text == "Open" else "neutral"
            self.chip.icon = "eye" if fallback_text == "Open" else "eye-off"
            self.pct.text = ""
            self.bar.value = 0
            self.caption.text = "Openness needs landmark tracking"
            return
        label, tone = STATE_LABELS.get(state, STATE_LABELS["unavailable"])
        self.state.text = label
        self.chip.tone = tone
        self.chip.icon = "eye-off" if state in ("closed", "unavailable") else "eye"
        if openness is None or state == "unavailable":
            self.pct.text = "—"
            self.bar.value = 0
            self.caption.text = "No reliable measurement" if ear is None else f"EAR {ear:.3f} · not reliable"
        else:
            self.pct.text = f"{min(100, max(0, openness * 100)):.0f}%"
            self.bar.value = max(0.0, min(1.0, openness))
            self.bar.tone = "success" if state == "open" else "warning" if state == "partial" else "violet"
            self.caption.text = f"EAR {ear:.3f}" if ear is not None else ""
