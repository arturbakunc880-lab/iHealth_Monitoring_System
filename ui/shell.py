"""
ui/shell.py
───────────
Application frame: sidebar navigation, header, page container and overlay
layers (toasts).  Screens live in ``ui/screens``.

  ┌──────────┬──────────────────────────────────────────────┐
  │ Sidebar  │ Header: title · status · bell · theme · user │
  │  nav     ├──────────────────────────────────────────────┤
  │  items   │ ScreenManager (fade + slide transition)      │
  │ session  │                                              │
  └──────────┴──────────────────────────────────────────────┘
"""

from __future__ import annotations

from datetime import datetime

from kivy.animation import Animation
from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.lang import Builder
from kivy.metrics import dp
from kivy.properties import BooleanProperty, ListProperty, NumericProperty, StringProperty
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.dropdown import DropDown
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.screenmanager import ScreenManager, TransitionBase

from ui.components import HoverBehavior, ToastLayer, _animate
from ui.theme import RAIL_W, SIDEBAR_W

NAV = [
    ("overview", "Overview", "layout-dashboard", "MONITOR"),
    ("live", "Live Monitoring", "scan-face", "MONITOR"),
    ("eye_health", "Eye Health", "eye", "MONITOR"),
    ("statistics", "Statistics", "chart-column", "INSIGHTS"),
    ("reports", "Reports", "file-text", "INSIGHTS"),
    ("settings", "Settings", "settings", "APP"),
]

COLLAPSE_BELOW = 1120


class FadeSlideTransition(TransitionBase):
    """New page fades in while rising slightly; old page fades out."""

    duration = NumericProperty(0.28)

    def on_progress(self, progress):
        p = 1 - (1 - progress) ** 3                     # ease-out cubic
        a, b = self.screen_in, self.screen_out
        a.opacity = p
        b.opacity = 1 - min(1, progress * 1.6)
        a.pos = (self.manager.x, self.manager.y - dp(14) * (1 - p))
        b.pos = (self.manager.x, self.manager.y)

    def on_complete(self):
        self.screen_in.opacity = 1
        self.screen_in.pos = self.manager.pos
        self.screen_out.opacity = 1
        super().on_complete()


class NavItem(HoverBehavior, ButtonBehavior, BoxLayout):
    name = StringProperty("")
    label = StringProperty("")
    icon = StringProperty("")
    active = BooleanProperty(False)
    collapsed = BooleanProperty(False)

    def __init__(self, **kwargs):
        kwargs.setdefault("hand_cursor", True)
        super().__init__(**kwargs)


class NavGroupLabel(BoxLayout):
    text = StringProperty("")
    collapsed = BooleanProperty(False)


class Sidebar(BoxLayout):
    collapsed = BooleanProperty(False)
    current = StringProperty("overview")
    hl_y = NumericProperty(0)
    hl_ready = BooleanProperty(False)
    status_text = StringProperty("Starting…")
    status_tone = StringProperty("neutral")
    session_text = StringProperty("00:00")
    next_break_text = StringProperty("")
    break_progress = NumericProperty(0.0)
    short = BooleanProperty(False)          # window too short for the session card

    def __init__(self, on_navigate, **kwargs):
        super().__init__(**kwargs)
        Window.bind(height=lambda _w, h: setattr(self, "short", h < dp(800)))
        self.short = Window.height < dp(800)
        self._on_navigate = on_navigate
        self.items: dict[str, NavItem] = {}
        nav = self.ids.nav
        group = None
        for name, label, icon_name, grp in NAV:
            if grp != group:
                nav.add_widget(NavGroupLabel(text=grp))
                group = grp
            item = NavItem(name=name, label=label, icon=icon_name)
            item.bind(on_release=lambda it: self._on_navigate(it.name), y=self._item_moved)
            self.items[name] = item
            nav.add_widget(item)
        self.bind(collapsed=self._sync_collapsed, current=self._sync_active)
        nav.bind(pos=self._snap, size=self._snap)
        Clock.schedule_once(lambda *_: (self._sync_collapsed(), self._sync_active(animate=False)), 0)

    def _sync_collapsed(self, *_):
        for child in self.ids.nav.children:
            child.collapsed = self.collapsed
        Clock.schedule_once(self._snap, 0)

    def _sync_active(self, *_, animate=True):
        for name, item in self.items.items():
            item.active = name == self.current
        item = self.items.get(self.current)
        if item is None:
            return
        if animate and self.hl_ready:
            _animate(self, duration=0.3, transition="out_cubic", hl_y=item.y)
        else:
            self.hl_y = item.y
            self.hl_ready = True

    def _item_moved(self, item, _y):
        # Layout settled or changed (e.g. collapse) → keep the pill on the active item.
        if item.name == self.current:
            self._snap()

    def _snap(self, *_):
        item = self.items.get(self.current)
        if item is not None:
            Animation.cancel_all(self, "hl_y")
            self.hl_y = item.y
            self.hl_ready = True


class NotificationRow(BoxLayout):
    title = StringProperty("")
    message = StringProperty("")
    tone = StringProperty("info")
    icon = StringProperty("info")
    when = StringProperty("")


class NotificationPanel(DropDown):
    pass


class Header(BoxLayout):
    title = StringProperty("")
    subtitle = StringProperty("")
    status_text = StringProperty("Starting")
    status_tone = StringProperty("neutral")
    status_pulse = BooleanProperty(False)
    unread = BooleanProperty(False)
    compact = BooleanProperty(False)


class Shell(FloatLayout):
    """Root widget: frame + toast layer."""

    current = StringProperty("overview")
    notifications = ListProperty([])

    def __init__(self, screens: dict, **kwargs):
        super().__init__(**kwargs)
        self.app = App.get_running_app()
        frame = BoxLayout(orientation="horizontal")
        self.sidebar = Sidebar(on_navigate=self.navigate)
        frame.add_widget(self.sidebar)
        main = BoxLayout(orientation="vertical")
        self.header = Header()
        main.add_widget(self.header)
        self.manager = ScreenManager(transition=FadeSlideTransition())
        for screen in screens.values():
            self.manager.add_widget(screen)
        main.add_widget(self.manager)
        frame.add_widget(main)
        self.add_widget(frame)
        self.toasts = ToastLayer()
        self.add_widget(self.toasts)
        self.screens = screens
        self.header.ids.bell.bind(on_release=self.open_notifications)
        self.header.ids.theme_btn.bind(on_release=lambda *_: self.app.toggle_theme())
        self._sidebar_target = None
        Window.bind(width=self._responsive)
        Clock.schedule_once(lambda *_: self._responsive(Window, Window.width), 0)
        self.navigate("overview", animate=False)

    # ── navigation ─────────────────────────────────────────────────────────

    def navigate(self, name: str, animate: bool = True):
        if name not in self.screens:
            return
        self.manager.transition.duration = 0.28 if (animate and self.app.theme.animate) else 0.0
        self.current = name
        self.sidebar.current = name
        screen = self.screens[name]
        self.header.title = screen.title
        self.header.subtitle = screen.subtitle or datetime.now().strftime("%A, %d %B")
        if self.manager.current != name:
            self.manager.current = name

    def _responsive(self, _w, width):
        collapsed = width < dp(COLLAPSE_BELOW)
        self.sidebar.collapsed = collapsed
        self.header.compact = width < dp(1000)
        target = RAIL_W if collapsed else SIDEBAR_W
        if getattr(self, "_sidebar_target", None) != target:
            self._sidebar_target = target
            _animate(self.sidebar, duration=0.22, width=target)

    # ── notifications ──────────────────────────────────────────────────────

    def open_notifications(self, button):
        panel = NotificationPanel(auto_width=False, width=dp(360))
        items = list(reversed(self.notifications[-20:]))
        if not items:
            panel.add_widget(NotificationRow(title="You're all caught up",
                                             message="Notifications from iHealth appear here.",
                                             tone="neutral", icon="bell"))
        for n in items:
            panel.add_widget(NotificationRow(title=n["title"], message=n["message"], tone=n["tone"],
                                             icon=n["icon"], when=n["time"].strftime("%H:%M")))
        self.header.unread = False
        panel.open(button)


KV = r"""
#:import dp kivy.metrics.dp
#:import sp kivy.metrics.sp
#:import icon ui.icons.icon
#:import mix ui.theme.mix
#:import SIDEBAR_W ui.theme.SIDEBAR_W
#:import HEADER_H ui.theme.HEADER_H
#:import tone_fg ui.style_helpers.tone_fg

<NavGroupLabel>:
    size_hint_y: None
    height: dp(14) if self.collapsed else dp(30)
    padding: [dp(24), dp(10), 0, 0]
    Label:
        text: root.text
        font_name: 'InterMedium'
        font_size: sp(10.5)
        color: app.theme.faint
        opacity: 0 if root.collapsed else 1
        halign: 'left'
        valign: 'bottom'
        text_size: self.size

<NavItem>:
    size_hint_y: None
    height: dp(42)
    # Icon keeps a fixed width; collapsing only re-centres it via padding.
    padding: [dp(26), 0, dp(12), 0] if not self.collapsed else [(self.width - dp(20)) / 2, 0, 0, 0]
    spacing: dp(12)
    canvas.before:
        Color:
            rgba: (0, 0, 0, 0) if self.active else app.theme.control[:3] + [0.7 * self.hover_t]
        SmoothRoundedRectangle:
            pos: self.x + dp(12), self.y + dp(1)
            size: self.width - dp(24), self.height - dp(2)
            radius: [dp(10)]
    Label:
        font_name: 'Icons'
        text: icon(root.icon)
        font_size: sp(18)
        color: app.theme.accent if root.active else mix(app.theme.muted, app.theme.text, root.hover_t)
        size_hint_x: None
        width: dp(20)
    Label:
        text: root.label
        font_name: 'InterMedium'
        font_size: sp(13.5)
        color: app.theme.text if root.active else mix(app.theme.muted, app.theme.text, root.hover_t)
        halign: 'left'
        valign: 'middle'
        text_size: self.size
        opacity: 0 if root.collapsed else 1
        shorten: True

<Sidebar>:
    orientation: 'vertical'
    size_hint_x: None
    width: SIDEBAR_W
    padding: [0, dp(20), 0, dp(16)]
    spacing: dp(6)
    canvas.before:
        Color:
            rgba: app.theme.sidebar
        Rectangle:
            pos: self.pos
            size: self.size
        Color:
            rgba: app.theme.border
        Rectangle:
            pos: self.right - dp(1), self.y
            size: dp(1), self.height
        Color:
            rgba: app.theme.accent_soft if self.hl_ready else (0, 0, 0, 0)
        SmoothRoundedRectangle:
            pos: self.x + dp(12), self.hl_y + dp(1)
            size: self.width - dp(24), dp(40)
            radius: [dp(10)]
        Color:
            rgba: app.theme.accent if self.hl_ready else (0, 0, 0, 0)
        SmoothRoundedRectangle:
            pos: self.x + dp(12), self.hl_y + dp(12)
            size: dp(3), dp(18)
            radius: [dp(1.5)]
    BoxLayout:
        size_hint_y: None
        height: dp(44)
        padding: [dp(24), 0, dp(16), 0] if not root.collapsed else [dp(20), 0, 0, 0]
        spacing: dp(12)
        RelativeLayout:
            size_hint: None, None
            size: dp(36), dp(36)
            pos_hint: {'center_y': 0.5}
            canvas.before:
                Color:
                    rgba: app.theme.accent
                SmoothRoundedRectangle:
                    pos: 0, 0
                    size: self.size
                    radius: [dp(10)]
            Label:
                font_name: 'Icons'
                text: icon('scan-eye')
                font_size: sp(20)
                color: app.theme.accent_ink
        BoxLayout:
            orientation: 'vertical'
            opacity: 0 if root.collapsed else 1
            padding: [0, dp(4)]
            Label:
                text: 'iHealth'
                font_name: 'InterDisplay'
                font_size: sp(18)
                color: app.theme.text
                halign: 'left'
                valign: 'bottom'
                text_size: self.size
            Label:
                text: 'Eye wellness monitor'
                font_name: 'Inter'
                font_size: sp(11)
                color: app.theme.faint
                halign: 'left'
                valign: 'top'
                text_size: self.size
    Widget:
        size_hint_y: None
        height: dp(10)
    BoxLayout:
        id: nav
        orientation: 'vertical'
        size_hint_y: None
        height: self.minimum_height
        spacing: dp(2)
    Widget:
    BoxLayout:
        orientation: 'vertical'
        size_hint_y: None
        height: (dp(112) if not root.collapsed else dp(36)) if not root.short else 0
        opacity: 0 if root.short else 1
        padding: [dp(14), 0]
        RelativeLayout:
            canvas.before:
                Color:
                    rgba: app.theme.inset if not root.collapsed else (0, 0, 0, 0)
                SmoothRoundedRectangle:
                    pos: 0, 0
                    size: self.size
                    radius: [dp(12)]
                Color:
                    rgba: app.theme.border if not root.collapsed else (0, 0, 0, 0)
                SmoothLine:
                    rounded_rectangle: (0, 0, self.width, self.height, dp(12))
                    width: dp(1)
            BoxLayout:
                orientation: 'vertical'
                padding: dp(14)
                spacing: dp(6)
                opacity: 0 if root.collapsed else 1
                BoxLayout:
                    size_hint_y: None
                    height: dp(18)
                    spacing: dp(8)
                    Widget:
                        size_hint: None, None
                        size: dp(8), dp(8)
                        pos_hint: {'center_y': 0.5}
                        canvas:
                            Color:
                                rgba: tone_fg(app.theme, app.theme.rev, root.status_tone)
                            Ellipse:
                                pos: self.pos
                                size: self.size
                    Label:
                        text: root.status_text
                        font_name: 'InterMedium'
                        font_size: sp(12.5)
                        color: app.theme.text
                        halign: 'left'
                        valign: 'middle'
                        text_size: self.size
                        shorten: True
                Label:
                    text: 'Session  ' + root.session_text
                    font_name: 'InterDisplay'
                    font_size: sp(17)
                    color: app.theme.text
                    halign: 'left'
                    valign: 'middle'
                    text_size: self.size
                    size_hint_y: None
                    height: dp(24)
                MeterBar:
                    value: root.break_progress
                    bar_height: dp(4)
                    height: dp(8)
                Label:
                    text: root.next_break_text
                    font_name: 'Inter'
                    font_size: sp(11)
                    color: app.theme.muted
                    halign: 'left'
                    valign: 'middle'
                    text_size: self.size
                    size_hint_y: None
                    height: dp(16)
            Widget:
                size_hint: None, None
                size: dp(10), dp(10)
                pos: (self.parent.width - dp(10)) / 2, (self.parent.height - dp(10)) / 2
                opacity: 1 if root.collapsed else 0
                canvas:
                    Color:
                        rgba: tone_fg(app.theme, app.theme.rev, root.status_tone)
                    Ellipse:
                        pos: self.pos
                        size: self.size

<Header>:
    size_hint_y: None
    height: HEADER_H
    padding: [dp(32), dp(16), dp(24), dp(8)]
    spacing: dp(10)
    BoxLayout:
        orientation: 'vertical'
        spacing: dp(2)
        Label:
            text: root.title
            font_name: 'InterDisplay'
            font_size: sp(23)
            color: app.theme.text
            halign: 'left'
            valign: 'bottom'
            text_size: self.size
            shorten: True
        Label:
            text: root.subtitle
            font_name: 'Inter'
            font_size: sp(12.5)
            color: app.theme.muted
            halign: 'left'
            valign: 'top'
            text_size: self.size
            shorten: True
    Badge:
        text: root.status_text
        tone: root.status_tone
        pulse: root.status_pulse
        pos_hint: {'center_y': 0.5}
    IconButton:
        id: bell
        icon: 'bell'
        tip: 'Notifications'
        badge: root.unread
        pos_hint: {'center_y': 0.5}
    IconButton:
        id: theme_btn
        icon: 'sun' if app.theme.mode == 'dark' else 'moon'
        tip: 'Light theme' if app.theme.mode == 'dark' else 'Dark theme'
        pos_hint: {'center_y': 0.5}

<NotificationPanel>:
    max_height: dp(420)
    canvas.before:
        Color:
            rgba: app.theme.shadow
        BoxShadow:
            pos: self.pos
            size: self.size
            offset: 0, -dp(8)
            blur_radius: dp(30)
            border_radius: [dp(14)] * 4
        Color:
            rgba: app.theme.card
        SmoothRoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(14)]
        Color:
            rgba: app.theme.border
        SmoothLine:
            rounded_rectangle: (self.x, self.y, self.width, self.height, dp(14))
            width: dp(1)

<NotificationRow>:
    size_hint_y: None
    height: max(dp(58), txt.minimum_height + dp(20))
    padding: [dp(14), dp(10)]
    spacing: dp(12)
    IconChip:
        icon: root.icon
        tone: root.tone
        size_px: dp(32)
        pos_hint: {'top': 1}
    BoxLayout:
        id: txt
        orientation: 'vertical'
        size_hint_y: None
        height: self.minimum_height
        pos_hint: {'top': 1}
        spacing: dp(2)
        Text:
            text: root.title
            role: 'h3'
        Text:
            text: root.message
            role: 'caption'
            tone: 'muted'
    TextHug:
        text: root.when
        role: 'caption'
        tone: 'faint'
        pos_hint: {'top': 1}
"""

Builder.load_string(KV)
