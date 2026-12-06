"""
ui/charts.py
────────────
Lightweight, themed charts drawn directly on the Kivy canvas.

Why not Matplotlib here?  Native drawing follows the live theme (including the
animated light/dark cross-fade), supports hover tooltips and grow-in
animations, and adds no dependency.

Chart(Widget)
  labels      : x-axis labels (one per slot)
  series      : [{"name", "values": [float|None], "tone", "kind": "bar"|"line"}]
  stacked     : stack bar series on top of each other
  y_fmt       : callable(value) -> str for axis and tooltip
  threshold   : optional (value, tone, label) reference line
  sparkline   : minimal mode without axes (used on the Live screen)
"""

from __future__ import annotations

import math
from kivy.animation import Animation
from kivy.app import App
from kivy.clock import Clock
from kivy.core.text import Label as CoreLabel
from kivy.core.window import Window
from kivy.graphics import (Color, Ellipse, Line, Mesh, Rectangle, SmoothLine,
                           SmoothRoundedRectangle)
from kivy.metrics import dp, sp
from kivy.properties import (BooleanProperty, ListProperty, NumericProperty, ObjectProperty,
                             StringProperty)
from kivy.uix.widget import Widget

from ui.style_helpers import tone_fg

_TEX_CACHE: dict = {}


def _text_texture(text: str, size: float, color, bold: bool = False):
    key = (text, round(size, 1), tuple(round(c, 3) for c in color), bold)
    tex = _TEX_CACHE.get(key)
    if tex is None:
        lbl = CoreLabel(text=text, font_size=size, font_name="InterMedium" if bold else "Inter",
                        color=color)
        lbl.refresh()
        tex = lbl.texture
        if len(_TEX_CACHE) > 600:
            _TEX_CACHE.clear()
        _TEX_CACHE[key] = tex
    return tex


def nice_ceiling(value: float) -> float:
    if value <= 0:
        return 1.0
    exp = math.floor(math.log10(value))
    base = 10 ** exp
    for m in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if value <= m * base:
            return m * base
    return 10 * base


class Chart(Widget):
    labels = ListProperty([])
    series = ListProperty([])
    stacked = BooleanProperty(False)
    y_fmt = ObjectProperty(lambda v: f"{v:.0f}")
    y_min = NumericProperty(0.0)
    y_max = NumericProperty(-1.0)              # < 0 → automatic
    threshold = ObjectProperty(None, allownone=True)
    sparkline = BooleanProperty(False)
    empty_text = StringProperty("No data for this period")
    progress = NumericProperty(1.0)
    hover_index = NumericProperty(-1)
    animate_in = BooleanProperty(True)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._redraw = Clock.create_trigger(self._draw, -1)
        self.bind(pos=self._redraw, size=self._redraw, labels=self._redraw,
                  stacked=self._redraw, threshold=self._redraw, progress=self._redraw,
                  hover_index=self._redraw)
        self.bind(series=self._on_series)
        Window.bind(mouse_pos=self._on_mouse)
        Clock.schedule_once(self._bind_theme, 0)

    def _bind_theme(self, *_):
        app = App.get_running_app()
        if app is not None:
            app.theme.bind(rev=self._redraw)
        self._redraw()

    def _on_series(self, *_):
        app = App.get_running_app()
        if self.animate_in and not self.sparkline and app is not None and app.theme.animate:
            Animation.cancel_all(self, "progress")
            self.progress = 0.0
            Animation(progress=1.0, d=0.55, t="out_cubic").start(self)
        else:
            self._redraw()

    # ── geometry ───────────────────────────────────────────────────────────

    def _plot_rect(self):
        if self.sparkline:
            return self.x + dp(2), self.y + dp(3), self.width - dp(4), self.height - dp(6)
        left, bottom, top, right = dp(44), dp(24), dp(10), dp(6)
        return (self.x + left, self.y + bottom,
                max(1, self.width - left - right), max(1, self.height - bottom - top))

    def _n(self):
        return max([len(self.labels)] + [len(s.get("values", [])) for s in self.series] + [0])

    def _range(self):
        vals = []
        if self.stacked:
            n = self._n()
            for i in range(n):
                vals.append(sum((s["values"][i] or 0) for s in self.series
                                if s.get("kind", "bar") == "bar" and i < len(s["values"])))
        for s in self.series:
            if not self.stacked or s.get("kind") == "line":
                vals += [v for v in s.get("values", []) if v is not None]
        if self.threshold:
            vals.append(self.threshold[0])
        hi = self.y_max if self.y_max > 0 else nice_ceiling(max(vals + [0]) * 1.08)
        lo = self.y_min
        if hi <= lo:
            hi = lo + 1
        return lo, hi

    def _has_data(self):
        return any(v not in (None, 0) for s in self.series for v in s.get("values", []))

    # ── interaction ────────────────────────────────────────────────────────

    def _on_mouse(self, _w, pos):
        if self.sparkline or self.get_root_window() is None:
            return
        x, y = self.to_widget(*pos)
        px, py, pw, ph = self._plot_rect()
        n = self._n()
        if n and px <= x <= px + pw and py <= y <= py + ph:
            idx = int((x - px) / (pw / n))
            self.hover_index = min(n - 1, max(0, idx))
        elif self.hover_index != -1:
            self.hover_index = -1

    # ── drawing ────────────────────────────────────────────────────────────

    def _draw(self, *_):
        app = App.get_running_app()
        if app is None:
            return
        th = app.theme
        self.canvas.clear()
        px, py, pw, ph = self._plot_rect()
        lo, hi = self._range()
        n = self._n()
        to_y = lambda v: py + (v - lo) / (hi - lo) * ph * self.progress  # noqa: E731

        with self.canvas:
            if not self.sparkline:
                self._draw_grid(th, px, py, pw, ph, lo, hi)
            if not self._has_data() or n == 0:
                if not self.sparkline:
                    tex = _text_texture(self.empty_text, sp(13), list(th.faint))
                    Color(1, 1, 1, 1)
                    Rectangle(texture=tex, size=tex.size,
                              pos=(px + pw / 2 - tex.width / 2, py + ph / 2 - tex.height / 2))
                return
            slot = pw / n
            if 0 <= self.hover_index < n and not self.sparkline:
                Color(*th.control[:3], 0.7)
                SmoothRoundedRectangle(pos=(px + slot * self.hover_index + slot * 0.08, py),
                                       size=(slot * 0.84, ph), radius=[dp(6)])
            self._draw_bars(th, px, py, slot, n, lo, to_y)
            self._draw_lines(th, px, py, slot, n, to_y)
            if self.threshold and not self.sparkline:
                value, tone, label = self.threshold
                ty = py + (value - lo) / (hi - lo) * ph
                Color(*tone_fg(th, 0, tone)[:3], 0.8)
                Line(points=[px, ty, px + pw, ty], dash_length=dp(4), dash_offset=dp(4), width=1)
                if label:
                    tex = _text_texture(label, sp(10.5), tone_fg(th, 0, tone))
                    Color(1, 1, 1, 1)
                    Rectangle(texture=tex, size=tex.size,
                              pos=(px + pw - tex.width - dp(4), ty + dp(3)))
            if not self.sparkline:
                self._draw_x_labels(th, px, py, slot, n)
                self._draw_tooltip(th, px, py, pw, ph, slot, n)

    def _draw_grid(self, th, px, py, pw, ph, lo, hi):
        steps = 4
        for i in range(steps + 1):
            v = lo + (hi - lo) * i / steps
            y = py + ph * i / steps
            Color(*th.chart_grid)
            Line(points=[px, y, px + pw, y], width=1)
            tex = _text_texture(self.y_fmt(v), sp(10.5), list(th.faint))
            Color(1, 1, 1, 1)
            Rectangle(texture=tex, size=tex.size,
                      pos=(px - tex.width - dp(8), y - tex.height / 2))

    def _draw_x_labels(self, th, px, py, slot, n):
        if not self.labels:
            return
        every = max(1, math.ceil(n / max(1, int(self.width / dp(64)))))
        hov = self.hover_index
        for i, text in enumerate(self.labels):
            if i % every and i != hov:
                continue
            if 0 <= hov != i and abs(i - hov) * slot < dp(46):
                continue                           # keep the hovered label readable
            color = list(th.text) if i == self.hover_index else list(th.faint)
            tex = _text_texture(str(text), sp(10.5), color)
            Color(1, 1, 1, 1)
            Rectangle(texture=tex, size=tex.size,
                      pos=(px + slot * (i + 0.5) - tex.width / 2, py - tex.height - dp(7)))

    def _draw_bars(self, th, px, py, slot, n, lo, to_y):
        bars = [s for s in self.series if s.get("kind", "bar") == "bar"]
        if not bars:
            return
        groups = 1 if self.stacked else len(bars)
        bw = min(dp(30), slot * (0.56 if groups == 1 else 0.72) / groups)
        for i in range(n):
            base = to_y(lo)
            for g, s in enumerate(bars):
                v = s["values"][i] if i < len(s["values"]) else None
                if not v:
                    continue
                color = tone_fg(th, 0, s.get("tone", "accent"))
                if 0 <= self.hover_index != i:
                    color = color[:3] + [0.55]
                Color(*color)
                if self.stacked:
                    x = px + slot * (i + 0.5) - bw / 2
                    y0 = base
                    h = to_y(v) - to_y(lo)
                    is_top = all(not (b["values"][i] if i < len(b["values"]) else None)
                                 for b in bars[g + 1:])
                    r = min(dp(5), bw / 2) if is_top else 0
                    SmoothRoundedRectangle(pos=(x, y0), size=(bw, max(1, h)), radius=[r, r, 0, 0])
                    base = y0 + h
                else:
                    x = px + slot * (i + 0.5) - groups * bw / 2 - (groups - 1) * dp(1) + g * (bw + dp(2))
                    h = to_y(v) - to_y(lo)
                    r = min(dp(5), bw / 2)
                    SmoothRoundedRectangle(pos=(x, base), size=(bw, max(1, h)), radius=[r, r, 0, 0])

    def _draw_lines(self, th, px, py, slot, n, to_y):
        for s in self.series:
            if s.get("kind") != "line":
                continue
            color = tone_fg(th, 0, s.get("tone", "accent"))
            segments, cur = [], []
            for i, v in enumerate(s["values"][:n]):
                if v is None:
                    if cur:
                        segments.append(cur)
                    cur = []
                else:
                    cur.append((px + slot * (i + 0.5), to_y(v), i))
            if cur:
                segments.append(cur)
            base_y = py
            for seg in segments:
                if len(seg) >= 2 and s.get("area", True):
                    verts, idx = [], []
                    for k, (x, y, _i) in enumerate(seg):
                        verts += [x, base_y, 0, 0, x, y, 0, 0]
                        idx += [2 * k, 2 * k + 1]
                    Color(*color[:3], 0.10 if not self.sparkline else 0.14)
                    Mesh(vertices=verts, indices=idx, mode="triangle_strip")
                Color(*color)
                if len(seg) >= 2:
                    pts = [c for (x, y, _i) in seg for c in (x, y)]
                    SmoothLine(points=pts, width=dp(1.1) if self.sparkline else dp(1.25))
                show_dots = not self.sparkline and n <= 31
                for (x, y, i) in seg:
                    if show_dots or len(seg) == 1 or i == self.hover_index:
                        r = dp(4.5) if i == self.hover_index else dp(3)
                        Color(*th.card)
                        Ellipse(pos=(x - r - dp(1.5), y - r - dp(1.5)), size=(2 * r + dp(3),) * 2)
                        Color(*color)
                        Ellipse(pos=(x - r, y - r), size=(2 * r, 2 * r))

    def _draw_tooltip(self, th, px, py, pw, ph, slot, n):
        i = self.hover_index
        if not (0 <= i < n):
            return
        lines = [str(self.labels[i]) if i < len(self.labels) else ""]
        for s in self.series:
            v = s["values"][i] if i < len(s["values"]) else None
            name = s.get("name", "")
            lines.append(f"{name}: {'—' if v is None else self.y_fmt(v)}" if name
                         else ("—" if v is None else self.y_fmt(v)))
        texes = [_text_texture(t, sp(11.5), list(th.text), bold=(k == 0))
                 for k, t in enumerate(lines) if t]
        w = max(t.width for t in texes) + dp(20)
        h = sum(t.height for t in texes) + dp(14) + dp(3) * (len(texes) - 1)
        cx = px + slot * (i + 0.5)
        x = min(max(px, cx - w / 2), px + pw - w)
        y = py + ph - h - dp(2)
        Color(*th.shadow)
        SmoothRoundedRectangle(pos=(x, y - dp(2)), size=(w, h), radius=[dp(8)])
        Color(*th.card)
        SmoothRoundedRectangle(pos=(x, y), size=(w, h), radius=[dp(8)])
        Color(*th.border)
        SmoothLine(rounded_rectangle=(x, y, w, h, dp(8)), width=dp(1))
        ty = y + h - dp(7)
        for t in texes:
            ty -= t.height
            Color(1, 1, 1, 1)
            Rectangle(texture=t, size=t.size, pos=(x + dp(10), ty))
            ty -= dp(3)


def make_series(name: str, values, tone: str = "accent", kind: str = "bar", area: bool = True):
    return {"name": name, "values": list(values), "tone": tone, "kind": kind, "area": area}
