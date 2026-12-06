"""
ui/screens/base.py
──────────────────
Shared building blocks for the seven application screens.

AppScreen        scrollable page with consistent padding; hooks:
                   on_packet(packet)  – 4 Hz while visible (live data)
                   refresh_data()     – on enter and every 15 s (database)
                   on_content_width(w) – responsive layout
ResponsiveGrid   GridLayout whose column count follows the available width
SectionTitle     title + optional caption + right-aligned slot
Avatar           initials in a coloured circle
"""

from __future__ import annotations

from typing import Optional

from kivy.app import App
from kivy.clock import Clock
from kivy.graphics import Color, SmoothEllipse
from kivy.metrics import dp, sp
from kivy.properties import ListProperty, NumericProperty, StringProperty
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.relativelayout import RelativeLayout
from kivy.uix.screenmanager import Screen
from kivy.uix.scrollview import ScrollView
from kivy.uix.widget import Widget
from kivy.utils import get_color_from_hex

from ui.components import Card, Text
from ui.theme import AVATAR_COLORS

DATA_REFRESH_SECONDS = 15.0


class ResponsiveGrid(GridLayout):
    """``breakpoints``: [(min_width_dp, cols), ...] evaluated widest first."""

    breakpoints = ListProperty([(0, 1)])
    row_height = NumericProperty(dp(148))

    def __init__(self, **kwargs):
        kwargs.setdefault("spacing", dp(16))
        super().__init__(**kwargs)
        self.size_hint_y = None
        self.row_force_default = True
        self.bind(width=self._update, breakpoints=self._update, row_height=self._update,
                  children=self._update)
        self._update()

    def _update(self, *_):
        cols = 1
        for min_w, c in sorted(self.breakpoints, key=lambda bp: -bp[0]):
            if self.width >= dp(min_w):
                cols = c
                break
        self.cols = max(1, cols)
        self.row_default_height = self.row_height
        rows = max(1, -(-len(self.children) // self.cols))
        self.height = rows * self.row_height + (rows - 1) * self.spacing[1]


class SectionTitle(BoxLayout):
    def __init__(self, title: str, caption: str = "", right: Optional[Widget] = None, **kwargs):
        super().__init__(orientation="horizontal", size_hint_y=None, height=dp(40),
                         spacing=dp(12), **kwargs)
        col = BoxLayout(orientation="vertical", spacing=dp(2))
        col.add_widget(Text(text=title, role="h2"))
        if caption:
            col.add_widget(Text(text=caption, role="caption", tone="muted", wrap=False))
        self.add_widget(col)
        if right is not None:
            right.pos_hint = {"center_y": 0.5}
            self.add_widget(right)


class Avatar(RelativeLayout):
    initials = StringProperty("U")
    color_name = StringProperty("teal")
    diameter = NumericProperty(dp(36))

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.size_hint = (None, None)
        # Drawn in the main canvas: KV may create this widget before applying
        # RelativeLayout's transform to canvas.before.
        with self.canvas:
            self._c = Color(*get_color_from_hex(AVATAR_COLORS["teal"]))
            self._e = SmoothEllipse(pos=(0, 0), size=self.size)
        self._lbl = Label(font_name="InterMedium", color=(1, 1, 1, 1))
        self.add_widget(self._lbl)
        self.bind(initials=self._sync, color_name=self._sync, diameter=self._sync, size=self._sync)
        self._sync()
        Clock.schedule_once(lambda *_: self._trigger_layout(), 0)

    def _sync(self, *_):
        self.size = (self.diameter, self.diameter)
        self._e.size = self.size
        self._c.rgba = get_color_from_hex(AVATAR_COLORS.get(self.color_name, AVATAR_COLORS["teal"]))
        self._lbl.text = self.initials
        self._lbl.font_size = self.diameter * 0.38


class AppScreen(Screen):
    """Base page: scroll container + data/packet hooks."""

    title = StringProperty("")
    subtitle = StringProperty("")
    nav_icon = StringProperty("house")

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.app = App.get_running_app()
        self.scroll = ScrollView(do_scroll_x=False, bar_width=dp(6), scroll_type=["bars", "content"],
                                 bar_inactive_color=(0.5, 0.5, 0.5, 0.15),
                                 bar_color=(0.5, 0.5, 0.5, 0.45), smooth_scroll_end=12)
        self.content = BoxLayout(orientation="vertical", size_hint_y=None,
                                 padding=[dp(32), dp(8), dp(32), dp(32)], spacing=dp(20))
        self.content.bind(minimum_height=self.content.setter("height"))
        self.scroll.add_widget(self.content)
        self.add_widget(self.scroll)
        self._data_event = None
        self.scroll.bind(width=lambda *_: self.on_content_width(self.scroll.width))
        self.build()

    # Hooks for subclasses ────────────────────────────────────────────────

    def build(self):
        pass

    def on_packet(self, packet):
        pass

    def refresh_data(self):
        pass

    def on_content_width(self, width):
        pass

    # Lifecycle ───────────────────────────────────────────────────────────

    def on_pre_enter(self, *_):
        self._safe_refresh()

    def on_enter(self, *_):
        if self._data_event is None:
            self._data_event = Clock.schedule_interval(lambda *_: self._safe_refresh(),
                                                       DATA_REFRESH_SECONDS)

    def on_leave(self, *_):
        if self._data_event is not None:
            self._data_event.cancel()
            self._data_event = None

    def _safe_refresh(self):
        try:
            self.refresh_data()
        except Exception as exc:                       # never break navigation
            import logging
            logging.getLogger("iHealth.ui").exception("refresh_data failed")
            self.app.notify("Could not load statistics", str(exc), "danger")

    # Helpers ─────────────────────────────────────────────────────────────

    def card(self, height: Optional[float] = None, **kwargs) -> Card:
        c = Card(**kwargs)
        if height is not None:
            c.size_hint_y = None
            c.height = height
        return c


def card_title(text: str, caption: str = "", right: Optional[Widget] = None) -> BoxLayout:
    row = BoxLayout(size_hint_y=None, height=dp(38) if caption else dp(26), spacing=dp(10))
    col = BoxLayout(orientation="vertical", spacing=dp(1))
    col.add_widget(Text(text=text, role="h3"))
    if caption:
        col.add_widget(Text(text=caption, role="caption", tone="muted", wrap=False))
    row.add_widget(col)
    if right is not None:
        right.pos_hint = {"center_y": 0.5}
        row.add_widget(right)
    return row


def fill(widget: Widget) -> Widget:
    widget.size_hint = (1, 1)
    return widget


def font_px(role_size: float) -> float:
    return sp(role_size)
