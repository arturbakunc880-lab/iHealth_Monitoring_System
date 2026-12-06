"""
ui/components.py
────────────────
Reusable, themed UI components for iHealth.

Every colour comes from ``app.theme`` (ui/theme.py); no screen defines its
own styling.  Components:

  Text / TextHug / Icon ........ typography
  Card ......................... surface with radius, hairline border, shadow
  AppButton / IconButton ....... primary, secondary, ghost, danger, subtle
  Badge ........................ status pill with optional pulsing dot
  IconChip ..................... tinted icon tile
  StatCard ..................... metric card with animated number
  MeterBar / ProgressRing ... animated progress indicators
  LinearGauge .................. value on a zoned scale (distance)
  SegmentedControl ............. sliding-indicator option switch
  ToggleSwitch ................. on/off switch
  TextField / Select / Stepper . inputs
  SettingRow / Divider ......... settings layout
  RoundedPreview ............... camera texture clipped to rounded corners
  ToastLayer ................... stacked toast notifications
  AppModal / confirm_dialog .... modal dialogs
"""

from __future__ import annotations

from typing import Callable, Optional

from kivy.animation import Animation
from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import (Color, Rectangle, RoundedRectangle, SmoothRoundedRectangle,
                           StencilPop, StencilPush, StencilUnUse, StencilUse)
from kivy.lang import Builder
from kivy.metrics import dp
from kivy.properties import (BooleanProperty, ListProperty, NumericProperty,
                             ObjectProperty, OptionProperty, StringProperty)
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.dropdown import DropDown
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.label import Label
from kivy.uix.modalview import ModalView
from kivy.uix.relativelayout import RelativeLayout
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

from ui.theme import TYPE, register_fonts

register_fonts()


def theme():
    return App.get_running_app().theme


def _animate(widget, duration=0.25, transition="out_cubic", **props):
    """Animate unless the user enabled 'reduce motion'."""
    Animation.cancel_all(widget, *props.keys())
    app = App.get_running_app()
    if app is not None and getattr(app, "theme", None) is not None and app.theme.animate:
        Animation(duration=duration, t=transition, **props).start(widget)
    else:
        for k, v in props.items():
            setattr(widget, k, v)


from ui.style_helpers import tone_fg


# ── Hover behaviour (desktop) ───────────────────────────────────────────────

class _CursorState:
    count = 0

    @classmethod
    def change(cls, delta):
        cls.count = max(0, cls.count + delta)
        try:
            Window.set_system_cursor("hand" if cls.count else "arrow")
        except Exception:
            pass


class HoverBehavior:
    """Adds ``hovered`` and an animated ``hover_t`` (0→1) to a widget."""

    hovered = BooleanProperty(False)
    hover_t = NumericProperty(0.0)
    hand_cursor = BooleanProperty(False)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        Window.bind(mouse_pos=self._hb_mouse)

    def _hb_mouse(self, _window, pos):
        inside = False
        if self.get_root_window() is not None and self.opacity > 0.05 and not self.disabled:
            # collide_point() expects parent coordinates.  Convert via the parent:
            # for RelativeLayout-based widgets self.to_widget() returns *local*
            # coordinates, which made hover fail on icon buttons.
            parent = self.parent
            px, py = parent.to_widget(*pos) if parent is not None else pos
            inside = self.collide_point(px, py)
        if inside != self.hovered:
            self.hovered = inside

    def on_hovered(self, _inst, value):
        _animate(self, duration=0.14, transition="out_quad", hover_t=1.0 if value else 0.0)
        if self.hand_cursor:
            _CursorState.change(1 if value else -1)

    def on_parent(self, _inst, parent):
        if parent is None and self.hovered:
            self.hovered = False


# ── Typography ──────────────────────────────────────────────────────────────

class Text(Label):
    role = OptionProperty("body", options=list(TYPE))
    tone = StringProperty("text")
    wrap = BooleanProperty(True)


class TextHug(Label):
    role = OptionProperty("body", options=list(TYPE))
    tone = StringProperty("text")


class Icon(Label):
    name = StringProperty("")
    tone = StringProperty("muted")


# ── Surfaces ────────────────────────────────────────────────────────────────

class Card(HoverBehavior, BoxLayout):
    interactive = BooleanProperty(False)
    flat = BooleanProperty(False)
    radius = NumericProperty(dp(16))


class ClickCard(ButtonBehavior, Card):
    pass


class Divider(Widget):
    pass


class Spacer(Widget):
    pass


# ── Buttons ─────────────────────────────────────────────────────────────────

class AppButton(HoverBehavior, ButtonBehavior, BoxLayout):
    text = StringProperty("")
    icon = StringProperty("")
    variant = OptionProperty("secondary",
                             options=["primary", "secondary", "ghost", "danger", "subtle"])
    compact = BooleanProperty(False)

    def __init__(self, **kwargs):
        kwargs.setdefault("hand_cursor", True)
        super().__init__(**kwargs)


class Tooltip(Label):
    """Small themed label shown above an icon button after a short hover."""


class IconButton(HoverBehavior, ButtonBehavior, RelativeLayout):
    icon = StringProperty("")
    variant = StringProperty("ghost")
    badge = BooleanProperty(False)
    tip = StringProperty("")

    def __init__(self, **kwargs):
        kwargs.setdefault("hand_cursor", True)
        super().__init__(**kwargs)
        self._tip_widget = None
        self._tip_event = None
        Clock.schedule_once(lambda *_: self._trigger_layout(), 0)

    def on_hovered(self, inst, value):
        super().on_hovered(inst, value)
        if value and self.tip:
            self._tip_event = Clock.schedule_once(self._show_tip, 0.45)
        else:
            self._hide_tip()

    def on_press(self):
        self._hide_tip()

    def on_parent(self, inst, parent):
        super().on_parent(inst, parent)
        if parent is None:
            self._hide_tip()

    def _show_tip(self, *_):
        if not self.hovered or self.get_root_window() is None or self._tip_widget is not None:
            return
        tip = Tooltip(text=self.tip)
        tip.texture_update()
        tip.size = (tip.texture_size[0] + dp(16), tip.texture_size[1] + dp(10))
        wx, wy = self.to_window(*self.pos)
        x = wx + self.width / 2 - tip.width / 2
        x = max(dp(4), min(x, Window.width - tip.width - dp(4)))
        y = wy + self.height + dp(6)
        if y + tip.height > Window.height:
            y = wy - tip.height - dp(6)
        tip.pos = (x, y)
        Window.add_widget(tip)
        self._tip_widget = tip

    def _hide_tip(self, *_):
        if self._tip_event is not None:
            self._tip_event.cancel()
            self._tip_event = None
        if self._tip_widget is not None:
            Window.remove_widget(self._tip_widget)
            self._tip_widget = None


# ── Badges & chips ──────────────────────────────────────────────────────────

class Badge(BoxLayout):
    text = StringProperty("")
    tone = StringProperty("neutral")
    dot = BooleanProperty(True)
    pulse = BooleanProperty(False)
    dot_alpha = NumericProperty(1.0)
    _pulse_anim = None

    def on_pulse(self, *_):
        if self._pulse_anim is not None:
            self._pulse_anim.cancel(self)
            self._pulse_anim = None
        self.dot_alpha = 1.0
        if self.pulse and theme().animate:
            anim = (Animation(dot_alpha=0.25, d=0.9, t="in_out_sine")
                    + Animation(dot_alpha=1.0, d=0.9, t="in_out_sine"))
            anim.repeat = True
            anim.start(self)
            self._pulse_anim = anim


class IconChip(RelativeLayout):
    icon = StringProperty("")
    tone = StringProperty("accent")
    size_px = NumericProperty(dp(36))

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # Layout bindings are created after KV rules ran → lay out explicitly.
        self.bind(size=self._trigger_layout)
        Clock.schedule_once(lambda *_: self._trigger_layout(), 0)


# ── Metric card ─────────────────────────────────────────────────────────────

class StatCard(Card):
    """Metric card; ``set_value`` animates numeric changes."""

    icon = StringProperty("activity")
    title = StringProperty("")
    unit = StringProperty("")
    caption = StringProperty("")
    tone = StringProperty("accent")
    caption_tone = StringProperty("muted")
    value_text = StringProperty("—")
    display = NumericProperty(0.0)
    fmt = StringProperty("{:.0f}")
    progress = NumericProperty(-1.0)          # < 0 → no progress bar

    _has_value = False

    def set_value(self, value: Optional[float], text: Optional[str] = None):
        if text is not None:
            self._has_value = False
            Animation.cancel_all(self, "display")
            self.value_text = text
            return
        if value is None:
            self._has_value = False
            Animation.cancel_all(self, "display")
            self.value_text = "—"
            return
        if not self._has_value:
            self._has_value = True
            self.display = float(value)
            self._render()
        elif abs(float(value) - self.display) > 1e-9:
            _animate(self, duration=0.6, transition="out_cubic", display=float(value))

    def on_display(self, *_):
        if self._has_value:
            self._render()

    def _render(self):
        try:
            self.value_text = self.fmt.format(self.display)
        except (ValueError, TypeError):
            self.value_text = str(self.display)


# ── Progress ────────────────────────────────────────────────────────────────

class MeterBar(Widget):
    value = NumericProperty(0.0)               # target 0..1
    shown = NumericProperty(0.0)               # animated
    tone = StringProperty("accent")
    bar_height = NumericProperty(dp(6))

    def on_value(self, *_):
        _animate(self, duration=0.5, shown=max(0.0, min(1.0, self.value)))


class ProgressRing(RelativeLayout):
    value = NumericProperty(0.0)
    shown = NumericProperty(0.0)
    thickness = NumericProperty(dp(10))
    tone = StringProperty("accent")
    smooth = BooleanProperty(True)             # animate changes

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        Clock.schedule_once(lambda *_: self._trigger_layout(), 0)

    def on_value(self, *_):
        v = max(0.0, min(1.0, self.value))
        if self.smooth:
            _animate(self, duration=0.6, transition="out_cubic", shown=v)
        else:
            self.shown = v


class LinearGauge(Widget):
    """Horizontal scale with coloured zones and an animated marker."""

    minimum = NumericProperty(20.0)
    maximum = NumericProperty(100.0)
    value = NumericProperty(-1.0)              # < 0 → no marker
    marker = NumericProperty(0.0)              # animated position 0..1
    zones = ListProperty([])                   # [(start, end, tone), ...]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        from kivy.graphics import InstructionGroup
        self._zones_group = InstructionGroup()
        self.canvas.add(self._zones_group)
        self._redraw = Clock.create_trigger(self._draw_zones, -1)
        self.bind(zones=self._redraw, pos=self._redraw, size=self._redraw,
                  minimum=self._redraw, maximum=self._redraw)
        Clock.schedule_once(lambda *_: theme().bind(rev=self._redraw), 0)

    def _draw_zones(self, *_):
        g = self._zones_group
        g.clear()
        app = App.get_running_app()
        if app is None or not self.zones:
            return
        h = dp(8)
        y = self.center_y - h / 2
        n = len(self.zones)
        for i, (start, end, tone) in enumerate(self.zones):
            x0 = self.x + self.width * self.frac(start)
            x1 = self.x + self.width * self.frac(end)
            if x1 - x0 < 1:
                continue
            gap = dp(1.5)
            x0 += gap if i > 0 else 0
            x1 -= gap if i < n - 1 else 0
            col = tone_fg(app.theme, 0, tone)
            g.add(Color(col[0], col[1], col[2], 0.75))
            r_left = h / 2 if i == 0 else dp(1.5)
            r_right = h / 2 if i == n - 1 else dp(1.5)
            g.add(SmoothRoundedRectangle(pos=(x0, y), size=(max(1, x1 - x0), h),
                                         radius=[r_left, r_right, r_right, r_left]))

    def on_value(self, *_):
        if self.value < 0:
            return
        frac = (self.value - self.minimum) / max(1e-6, self.maximum - self.minimum)
        _animate(self, duration=0.45, marker=max(0.0, min(1.0, frac)))

    def frac(self, v):
        return max(0.0, min(1.0, (v - self.minimum) / max(1e-6, self.maximum - self.minimum)))


# ── Inputs ──────────────────────────────────────────────────────────────────

class _SegmentButton(HoverBehavior, ButtonBehavior, Label):
    value = ObjectProperty(None)
    selected = BooleanProperty(False)

    def __init__(self, **kwargs):
        kwargs.setdefault("hand_cursor", True)
        super().__init__(**kwargs)


class SegmentedControl(BoxLayout):
    options = ListProperty([])                 # [(value, label), ...]
    value = ObjectProperty(None)
    ind_x = NumericProperty(0)
    ind_w = NumericProperty(0)

    def __init__(self, **kwargs):
        self.register_event_type("on_select")
        super().__init__(**kwargs)
        self.bind(options=self._rebuild, pos=self._snap, size=self._snap)
        Clock.schedule_once(lambda *_: self._rebuild(), 0)

    def on_select(self, value):
        pass

    def _rebuild(self, *_):
        self.clear_widgets()
        for value, label in self.options:
            btn = _SegmentButton(text=label, value=value, selected=value == self.value)
            btn.bind(on_release=self._clicked, width=self._snap)
            self.add_widget(btn)
        Clock.schedule_once(self._snap, 0)

    def _clicked(self, btn):
        if btn.value != self.value:
            self.value = btn.value
            self.dispatch("on_select", btn.value)

    def on_value(self, *_):
        for child in self.children:
            child.selected = child.value == self.value
        self._move(animated=True)

    def _target(self):
        for child in self.children:
            if child.value == self.value:
                return child
        return None

    def _snap(self, *_):
        self._move(animated=False)

    def _move(self, animated=True):
        t = self._target()
        if t is None:
            self.ind_w = 0
            return
        # Computed from widths so it is correct before children are positioned.
        buttons = list(reversed(self.children))
        i = buttons.index(t)
        x = self.padding[0] + sum(b.width for b in buttons[:i]) + i * self.spacing
        w = t.width
        if animated and self.ind_w > 0:
            _animate(self, duration=0.25, transition="out_cubic", ind_x=x, ind_w=w)
        else:
            Animation.cancel_all(self, "ind_x", "ind_w")
            self.ind_x, self.ind_w = x, w


class ToggleSwitch(HoverBehavior, ButtonBehavior, Widget):
    active = BooleanProperty(False)
    knob = NumericProperty(0.0)

    def __init__(self, **kwargs):
        kwargs.setdefault("hand_cursor", True)
        self.register_event_type("on_toggle")
        super().__init__(**kwargs)
        self.knob = 1.0 if self.active else 0.0

    def on_toggle(self, value):
        pass

    def on_release(self):
        self.active = not self.active
        self.dispatch("on_toggle", self.active)

    def on_active(self, *_):
        _animate(self, duration=0.18, transition="out_quad", knob=1.0 if self.active else 0.0)


class TextField(TextInput):
    pass


class _SelectOption(HoverBehavior, ButtonBehavior, BoxLayout):
    text = StringProperty("")
    value = ObjectProperty(None)
    selected = BooleanProperty(False)

    def __init__(self, **kwargs):
        kwargs.setdefault("hand_cursor", True)
        super().__init__(**kwargs)


class _ThemedDropDown(DropDown):
    pass


class Select(HoverBehavior, ButtonBehavior, BoxLayout):
    options = ListProperty([])                 # [(value, label)]
    value = ObjectProperty(None)
    label = StringProperty("")

    def __init__(self, **kwargs):
        kwargs.setdefault("hand_cursor", True)
        self.register_event_type("on_select")
        super().__init__(**kwargs)
        self.bind(options=self._sync_label, value=self._sync_label)
        self._sync_label()

    def on_select(self, value):
        pass

    def _sync_label(self, *_):
        self.label = next((lbl for v, lbl in self.options if v == self.value), "Select…")

    def on_release(self):
        dd = _ThemedDropDown(auto_width=False, width=max(self.width, dp(180)))
        for value, label in self.options:
            opt = _SelectOption(text=label, value=value, selected=value == self.value)
            opt.bind(on_release=lambda o, d=dd: d.select(o.value))
            dd.add_widget(opt)
        dd.bind(on_select=self._chosen)
        dd.open(self)

    def _chosen(self, _dd, value):
        if value != self.value:
            self.value = value
            self.dispatch("on_select", value)


class Stepper(BoxLayout):
    value = NumericProperty(0)
    minimum = NumericProperty(0)
    maximum = NumericProperty(100)
    step = NumericProperty(1)
    fmt = StringProperty("{:.0f}")
    unit = StringProperty("")

    def __init__(self, **kwargs):
        self.register_event_type("on_change")
        super().__init__(**kwargs)

    def on_change(self, value):
        pass

    def bump(self, direction: int):
        new = max(self.minimum, min(self.maximum, self.value + direction * self.step))
        if new != self.value:
            self.value = new
            self.dispatch("on_change", new)

    @property
    def text(self):
        return self.fmt.format(self.value) + (f" {self.unit}" if self.unit else "")


class SettingRow(BoxLayout):
    title = StringProperty("")
    description = StringProperty("")
    control = ObjectProperty(None, allownone=True)

    def on_control(self, *_):
        if "slot" not in self.ids:                 # still constructing
            Clock.schedule_once(self.on_control, 0)
            return
        slot = self.ids.slot
        if self.control is not None and self.control.parent is not None:
            self.control.parent.remove_widget(self.control)
        slot.clear_widgets()
        if self.control is not None:
            slot.add_widget(self.control)


class EmptyState(BoxLayout):
    icon = StringProperty("info")
    title = StringProperty("")
    text = StringProperty("")


# ── Camera preview with rounded clipping ────────────────────────────────────

class RoundedPreview(Widget):
    """Draws a texture clipped to rounded corners ('contain' or 'cover' fit)."""

    texture = ObjectProperty(None, allownone=True)
    radius = NumericProperty(dp(14))
    fit = OptionProperty("contain", options=["contain", "cover"])

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        with self.canvas:
            self._bg_color = Color(0, 0, 0, 1)
            self._bg = SmoothRoundedRectangle()
            # Stencil masks must not be anti-aliased (AA edges leave seams).
            StencilPush()
            self._mask = RoundedRectangle()
            StencilUse()
            self._img_color = Color(1, 1, 1, 1)
            self._img = Rectangle()
            StencilUnUse()
            self._mask2 = RoundedRectangle()
            StencilPop()
        self.bind(pos=self._layout, size=self._layout, texture=self._layout, radius=self._layout,
                  fit=self._layout)
        Clock.schedule_once(self._apply_theme, 0)

    def _apply_theme(self, *_):
        app = App.get_running_app()
        if app is not None:
            app.theme.bind(rev=lambda *_: self._layout())
        self._layout()

    def _layout(self, *_):
        app = App.get_running_app()
        if app is not None:
            self._bg_color.rgba = list(app.theme.inset)
        r = [self.radius] * 4
        for inst in (self._bg, self._mask, self._mask2):
            inst.pos, inst.size, inst.radius = self.pos, self.size, r
        tex = self.texture
        if tex is None:
            self._img.texture = None
            self._img_color.a = 0
            return
        self._img_color.a = 1
        tw, th = tex.size
        if tw == 0 or th == 0 or self.width == 0 or self.height == 0:
            return
        scale = (min if self.fit == "contain" else max)(self.width / tw, self.height / th)
        w, h = tw * scale, th * scale
        self._img.texture = tex
        self._img.size = (w, h)
        # x/y used directly: cached center_x/center_y can be stale inside a pos callback.
        self._img.pos = (self.x + (self.width - w) / 2, self.y + (self.height - h) / 2)

    def refresh(self):
        self.canvas.ask_update()


# ── Toasts ──────────────────────────────────────────────────────────────────

class Toast(Card):
    title = StringProperty("")
    message = StringProperty("")
    tone = StringProperty("info")
    icon = StringProperty("info")
    action_text = StringProperty("")
    action_cb = ObjectProperty(None, allownone=True)
    slide = NumericProperty(1.0)


class ToastLayer(FloatLayout):
    """Top-right toast stack. ``show`` is main-thread only."""

    MAX = 4

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.stack = BoxLayout(orientation="vertical", spacing=dp(10), size_hint=(None, None),
                               width=dp(360))
        self.stack.bind(minimum_height=self.stack.setter("height"))
        self.add_widget(self.stack)
        self.bind(size=self._place, pos=self._place)
        self.stack.bind(height=self._place)

    def _place(self, *_):
        self.stack.x = self.right - self.stack.width - dp(24)
        self.stack.top = self.top - dp(88)

    def collide_point(self, x, y):              # let clicks pass through empty space
        return self.stack.collide_point(x, y)

    def on_touch_down(self, touch):
        if self.stack.collide_point(*touch.pos):
            return self.stack.on_touch_down(touch)
        return False

    def on_touch_move(self, touch):
        return False

    def on_touch_up(self, touch):
        if self.stack.collide_point(*touch.pos):
            return self.stack.on_touch_up(touch)
        return False

    def show(self, title: str, message: str = "", tone: str = "info", icon_name: str = "",
             duration: float = 5.0, action_text: str = "", on_action: Optional[Callable] = None):
        icons = {"success": "circle-check", "warning": "triangle-alert",
                 "danger": "circle-alert", "info": "info", "accent": "sparkles"}
        toast = Toast(title=title, message=message, tone=tone,
                      icon=icon_name or icons.get(tone, "info"),
                      action_text=action_text, action_cb=on_action)
        toast.opacity = 0
        toast.slide = 1.0
        self.stack.add_widget(toast, index=len(self.stack.children))   # newest on top
        while len(self.stack.children) > self.MAX:
            self.stack.remove_widget(self.stack.children[0])
        _animate(toast, duration=0.32, transition="out_cubic", opacity=1, slide=0.0)
        if duration:
            Clock.schedule_once(lambda *_: self.dismiss(toast), duration)
        return toast

    def dismiss(self, toast):
        if toast.parent is None:
            return

        def _remove(*_):
            if toast.parent is not None:
                toast.parent.remove_widget(toast)

        if theme().animate:
            anim = Animation(opacity=0, slide=0.6, d=0.22, t="in_quad")
            anim.bind(on_complete=_remove)
            anim.start(toast)
        else:
            _remove()


# ── Modals ──────────────────────────────────────────────────────────────────

class AppModal(ModalView):
    pass


def confirm_dialog(title: str, text: str, confirm_text: str, on_confirm: Callable,
                   danger: bool = True, icon_name: str = "circle-alert"):
    modal = AppModal(size_hint=(None, None), size=(dp(440), dp(240)))
    card = Card(orientation="vertical", padding=dp(24), spacing=dp(14))
    head = BoxLayout(size_hint_y=None, height=dp(36), spacing=dp(12))
    head.add_widget(IconChip(icon=icon_name, tone="danger" if danger else "accent",
                             size_hint=(None, None), size=(dp(36), dp(36))))
    head.add_widget(Text(text=title, role="h2", pos_hint={"center_y": 0.5}))
    card.add_widget(head)
    card.add_widget(Text(text=text, tone="muted", role="small"))
    card.add_widget(Widget())
    row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(10))
    row.add_widget(Widget())
    cancel = AppButton(text="Cancel", variant="ghost")
    ok = AppButton(text=confirm_text, variant="danger" if danger else "primary")
    cancel.bind(on_release=lambda *_: modal.dismiss())

    def _ok(*_):
        modal.dismiss()
        on_confirm()

    ok.bind(on_release=_ok)
    row.add_widget(cancel)
    row.add_widget(ok)
    card.add_widget(row)
    modal.add_widget(card)
    modal.open()
    return modal


KV = r"""
#:import dp kivy.metrics.dp

# Disabled widgets are dimmed with opacity; keep label colours themed
# (Kivy's default disabled_color is near-white, invisible on light surfaces).
<Label>:
    disabled_color: self.color

#:import sp kivy.metrics.sp
#:import icon ui.icons.icon
#:import TYPE ui.theme.TYPE
#:import mix ui.theme.mix
#:import button_colors ui.style_helpers.button_colors
#:import tone_fg ui.style_helpers.tone_fg
#:import tone_bg ui.style_helpers.tone_bg
#:import text_color ui.style_helpers.text_color

<Text>:
    font_name: TYPE[self.role][0]
    font_size: sp(TYPE[self.role][1])
    color: text_color(app.theme, app.theme.rev, self.tone)
    halign: 'left'
    valign: 'middle'
    text_size: (self.width, None)
    shorten: not self.wrap
    max_lines: 0 if self.wrap else 1
    shorten_from: 'right'
    line_height: 1.18 if self.role in ('body', 'small', 'caption') else 1.0
    size_hint_y: None
    height: self.texture_size[1]

<TextHug>:
    font_name: TYPE[self.role][0]
    font_size: sp(TYPE[self.role][1])
    color: text_color(app.theme, app.theme.rev, self.tone)
    size_hint: None, None
    size: self.texture_size

<Icon>:
    font_name: 'Icons'
    text: icon(self.name)
    color: text_color(app.theme, app.theme.rev, self.tone)
    font_size: sp(18)
    halign: 'center'
    valign: 'middle'
    size_hint: None, None
    size: dp(22), dp(22)
    text_size: self.size

<Card>:
    orientation: 'vertical'
    padding: dp(20)
    spacing: dp(12)
    canvas.before:
        Color:
            rgba: (0, 0, 0, 0) if self.flat else app.theme.shadow
        BoxShadow:
            pos: self.pos
            size: self.size
            offset: 0, -dp(3) - dp(3) * self.hover_t
            blur_radius: dp(22) + dp(10) * self.hover_t
            spread_radius: -dp(8), -dp(8)
            border_radius: [self.radius] * 4
        Color:
            rgba: mix(app.theme.card, app.theme.card_hover, self.hover_t if self.interactive else 0)
        SmoothRoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [self.radius]
        Color:
            rgba: mix(app.theme.border, app.theme.faint, 0.35 * self.hover_t if self.interactive else 0)
        SmoothLine:
            rounded_rectangle: (self.x, self.y, self.width, self.height, self.radius)
            width: dp(1)

<Divider>:
    size_hint_y: None
    height: dp(1)
    canvas:
        Color:
            rgba: app.theme.divider
        Rectangle:
            pos: self.pos
            size: self.size

<AppButton>:
    size_hint: None, None
    height: dp(34) if self.compact else dp(40)
    width: self.minimum_width
    padding: [dp(12), 0] if self.compact else [dp(16), 0]
    spacing: dp(8) if self.icon and self.text else 0
    opacity: 0.42 if self.disabled else 1
    canvas.before:
        Color:
            rgba: button_colors(app.theme, app.theme.rev, self.variant, self.hover_t, self.state == 'down')[0]
        SmoothRoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(10)]
        Color:
            rgba: button_colors(app.theme, app.theme.rev, self.variant, self.hover_t, self.state == 'down')[2]
        SmoothLine:
            rounded_rectangle: (self.x, self.y, self.width, self.height, dp(10))
            width: dp(1)
    Label:
        font_name: 'Icons'
        text: icon(root.icon)
        font_size: sp(16)
        color: button_colors(app.theme, app.theme.rev, root.variant, root.hover_t, root.state == 'down')[1]
        size_hint: None, 1
        width: dp(18) if root.icon else 0
    Label:
        text: root.text
        font_name: 'InterMedium'
        font_size: sp(13.5)
        color: button_colors(app.theme, app.theme.rev, root.variant, root.hover_t, root.state == 'down')[1]
        size_hint: None, 1
        width: self.texture_size[0] if root.text else 0

<IconButton>:
    size_hint: None, None
    size: dp(38), dp(38)
    opacity: 0.42 if self.disabled else 1
    canvas.before:
        Color:
            rgba: button_colors(app.theme, app.theme.rev, self.variant, self.hover_t, self.state == 'down')[0]
        SmoothRoundedRectangle:
            pos: 0, 0
            size: self.size
            radius: [dp(10)]
    Label:
        font_name: 'Icons'
        text: icon(root.icon)
        font_size: sp(18)
        color: button_colors(app.theme, app.theme.rev, root.variant, root.hover_t, root.state == 'down')[1]
    Widget:
        size_hint: None, None
        size: dp(8), dp(8)
        pos: root.width - dp(11), root.height - dp(11)
        opacity: 1 if root.badge else 0
        canvas:
            Color:
                rgba: app.theme.danger
            Ellipse:
                pos: self.pos
                size: self.size

<Badge>:
    size_hint: None, None
    height: dp(26)
    width: self.minimum_width
    padding: [dp(10), 0]
    spacing: dp(7)
    canvas.before:
        Color:
            rgba: tone_bg(app.theme, app.theme.rev, self.tone)
        SmoothRoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [self.height / 2]
    Widget:
        size_hint: None, None
        size: (dp(7), dp(7)) if root.dot else (0, 0)
        pos_hint: {'center_y': 0.5}
        canvas:
            Color:
                rgba: tone_fg(app.theme, app.theme.rev, root.tone)[:3] + [root.dot_alpha]
            Ellipse:
                pos: self.pos
                size: self.size
    Label:
        text: root.text
        font_name: 'InterMedium'
        font_size: sp(12)
        color: tone_fg(app.theme, app.theme.rev, root.tone)
        size_hint: None, 1
        width: self.texture_size[0]

<IconChip>:
    size_hint: None, None
    size: self.size_px, self.size_px
    canvas.before:
        Color:
            rgba: tone_bg(app.theme, app.theme.rev, self.tone)
        SmoothRoundedRectangle:
            pos: 0, 0
            size: self.size
            radius: [self.width * 0.3]
    Label:
        font_name: 'Icons'
        text: icon(root.icon)
        font_size: root.size_px * 0.5
        color: tone_fg(app.theme, app.theme.rev, root.tone)

<StatCard>:
    padding: dp(18)
    spacing: dp(6)
    size_hint_y: None
    height: dp(148)
    BoxLayout:
        size_hint_y: None
        height: dp(34)
        spacing: dp(10)
        IconChip:
            icon: root.icon
            tone: root.tone
            size_px: dp(34)
        Text:
            text: root.title
            role: 'small'
            tone: 'muted'
            pos_hint: {'center_y': 0.5}
    Widget:
        size_hint_y: None
        height: dp(2)
    BoxLayout:
        size_hint_y: None
        height: dp(40)
        spacing: dp(6)
        TextHug:
            text: root.value_text
            role: 'metric'
            pos_hint: {'center_y': 0.5}
        TextHug:
            text: root.unit
            role: 'small'
            tone: 'muted'
            pos_hint: {'y': 0.12}
        Widget:
    Text:
        text: root.caption
        role: 'caption'
        tone: root.caption_tone
        wrap: False
    MeterBar:
        value: max(0, root.progress)
        tone: root.tone
        opacity: 1 if root.progress >= 0 else 0
        size_hint_y: None
        height: dp(6) if root.progress >= 0 else 0

<MeterBar>:
    size_hint_y: None
    height: self.bar_height
    canvas:
        Color:
            rgba: app.theme.control
        SmoothRoundedRectangle:
            pos: self.x, self.center_y - self.bar_height / 2
            size: self.width, self.bar_height
            radius: [self.bar_height / 2]
        Color:
            rgba: tone_fg(app.theme, app.theme.rev, self.tone) if self.shown > 0.001 else (0, 0, 0, 0)
        SmoothRoundedRectangle:
            pos: self.x, self.center_y - self.bar_height / 2
            size: max(self.bar_height, self.width * self.shown), self.bar_height
            radius: [self.bar_height / 2]

<ProgressRing>:
    canvas.before:
        Color:
            rgba: app.theme.control
        SmoothLine:
            circle: (self.width / 2, self.height / 2, min(self.width, self.height) / 2 - self.thickness / 2)
            width: self.thickness / 2
        Color:
            rgba: tone_fg(app.theme, app.theme.rev, self.tone) if self.shown > 0.002 else (0, 0, 0, 0)
        SmoothLine:
            circle: (self.width / 2, self.height / 2, min(self.width, self.height) / 2 - self.thickness / 2, 0, max(0.5, 360 * self.shown))
            width: self.thickness / 2
            cap: 'round'

<LinearGauge>:
    size_hint_y: None
    height: dp(22)
    canvas:
        Color:
            rgba: app.theme.control
        SmoothRoundedRectangle:
            pos: self.x, self.center_y - dp(4)
            size: self.width, dp(8)
            radius: [dp(4)]
    canvas.after:
        Color:
            rgba: app.theme.card if self.value >= 0 else (0, 0, 0, 0)
        Ellipse:
            pos: self.x + self.width * self.marker - dp(9), self.center_y - dp(9)
            size: dp(18), dp(18)
        Color:
            rgba: app.theme.text if self.value >= 0 else (0, 0, 0, 0)
        SmoothLine:
            circle: (self.x + self.width * self.marker, self.center_y, dp(7))
            width: dp(2)

<_SegmentButton>:
    font_name: 'InterMedium'
    font_size: sp(13)
    color: app.theme.text if self.selected else mix(app.theme.muted, app.theme.text, self.hover_t)
    size_hint_x: None
    width: self.texture_size[0] + dp(28)

<SegmentedControl>:
    size_hint: None, None
    height: dp(38)
    width: self.minimum_width
    padding: dp(3)
    canvas.before:
        Color:
            rgba: app.theme.control
        SmoothRoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(10)]
        Color:
            rgba: app.theme.card if self.ind_w > 0 else (0, 0, 0, 0)
        SmoothRoundedRectangle:
            pos: self.x + self.ind_x, self.y + dp(3)
            size: self.ind_w, self.height - dp(6)
            radius: [dp(8)]
        Color:
            rgba: app.theme.border if self.ind_w > 0 else (0, 0, 0, 0)
        SmoothLine:
            rounded_rectangle: (self.x + self.ind_x, self.y + dp(3), max(1, self.ind_w), self.height - dp(6), dp(8))
            width: dp(1)

<ToggleSwitch>:
    size_hint: None, None
    size: dp(44), dp(26)
    opacity: 0.42 if self.disabled else 1
    canvas:
        Color:
            rgba: mix(mix(app.theme.control, app.theme.control_hover, self.hover_t), app.theme.accent, self.knob)
        SmoothRoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [self.height / 2]
        Color:
            rgba: 1, 1, 1, 1
        SmoothEllipse:
            pos: self.x + dp(3) + (self.width - self.height) * self.knob, self.y + dp(3)
            size: self.height - dp(6), self.height - dp(6)

<TextField>:
    multiline: False
    write_tab: False
    size_hint_y: None
    height: dp(40)
    font_name: 'Inter'
    font_size: sp(14)
    padding: [dp(12), (self.height - self.line_height) / 2]
    background_normal: ''
    background_active: ''
    background_color: 0, 0, 0, 0
    foreground_color: app.theme.text
    hint_text_color: app.theme.faint
    cursor_color: app.theme.accent
    selection_color: app.theme.accent[:3] + [0.3]
    canvas.before:
        Color:
            rgba: app.theme.inset
        SmoothRoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(10)]
        Color:
            rgba: app.theme.accent if self.focus else app.theme.border
        SmoothLine:
            rounded_rectangle: (self.x, self.y, self.width, self.height, dp(10))
            width: dp(1.2) if self.focus else dp(1)
        # TextInput draws its text with the last colour set in canvas.before.
        Color:
            rgba: (self.disabled_foreground_color if self.disabled else (self.foreground_color if self.text else self.hint_text_color))

<Select>:
    size_hint: None, None
    height: dp(38)
    width: dp(200)
    padding: [dp(12), 0]
    spacing: dp(8)
    canvas.before:
        Color:
            rgba: mix(app.theme.control, app.theme.control_hover, self.hover_t)
        SmoothRoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(10)]
        Color:
            rgba: app.theme.border
        SmoothLine:
            rounded_rectangle: (self.x, self.y, self.width, self.height, dp(10))
            width: dp(1)
    Label:
        text: root.label
        font_name: 'InterMedium'
        font_size: sp(13.5)
        color: app.theme.text
        halign: 'left'
        valign: 'middle'
        text_size: self.size
        shorten: True
    Label:
        font_name: 'Icons'
        text: icon('chevron-down')
        font_size: sp(16)
        color: app.theme.muted
        size_hint_x: None
        width: dp(18)

<_ThemedDropDown>:
    max_height: dp(320)
    bar_width: dp(4)
    canvas.before:
        Color:
            rgba: app.theme.shadow
        BoxShadow:
            pos: self.pos
            size: self.size
            offset: 0, -dp(6)
            blur_radius: dp(24)
            border_radius: [dp(12)] * 4
        Color:
            rgba: app.theme.card
        SmoothRoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(12)]
        Color:
            rgba: app.theme.border
        SmoothLine:
            rounded_rectangle: (self.x, self.y, self.width, self.height, dp(12))
            width: dp(1)

<_SelectOption>:
    size_hint_y: None
    height: dp(38)
    padding: [dp(14), 0]
    canvas.before:
        Color:
            rgba: app.theme.accent_soft if self.selected else mix(app.theme.card, app.theme.control, self.hover_t)
        SmoothRoundedRectangle:
            pos: self.x + dp(4), self.y + dp(2)
            size: self.width - dp(8), self.height - dp(4)
            radius: [dp(8)]
    Label:
        text: root.text
        font_name: 'InterMedium' if root.selected else 'Inter'
        font_size: sp(13.5)
        color: app.theme.accent if root.selected else app.theme.text
        halign: 'left'
        valign: 'middle'
        text_size: self.size

<Stepper>:
    size_hint: None, None
    height: dp(38)
    width: dp(170)
    spacing: dp(4)
    IconButton:
        icon: 'minus'
        variant: 'secondary'
        disabled: root.value <= root.minimum
        on_release: root.bump(-1)
    Label:
        text: root.fmt.format(root.value) + ((' ' + root.unit) if root.unit else '')
        font_name: 'InterMedium'
        font_size: sp(13.5)
        color: app.theme.text
    IconButton:
        icon: 'plus'
        variant: 'secondary'
        disabled: root.value >= root.maximum
        on_release: root.bump(1)

<SettingRow>:
    size_hint_y: None
    height: max(dp(64), info.height + dp(24))
    spacing: dp(24)
    BoxLayout:
        id: info
        orientation: 'vertical'
        size_hint_y: None
        height: self.minimum_height
        pos_hint: {'center_y': 0.5}
        spacing: dp(3)
        Text:
            text: root.title
            role: 'h3'
        Text:
            text: root.description
            role: 'caption'
            tone: 'muted'
            opacity: 1 if root.description else 0
            height: self.texture_size[1] if root.description else 0
    AnchorLayout:
        id: slot
        anchor_x: 'right'
        size_hint_x: None
        width: max(dp(60), (root.control.width if root.control else 0))


<EmptyState>:
    orientation: 'vertical'
    spacing: dp(10)
    padding: dp(16)
    Widget:
    IconChip:
        icon: root.icon
        tone: 'neutral'
        size_px: dp(48)
        pos_hint: {'center_x': 0.5}
    Text:
        text: root.title
        role: 'h3'
        halign: 'center'
    Text:
        text: root.text
        role: 'small'
        tone: 'muted'
        halign: 'center'
    Widget:

<Toast>:
    size_hint: None, None
    width: dp(360)
    height: self.minimum_height
    padding: dp(16)
    spacing: dp(8)
    radius: dp(14)
    canvas.before:
        PushMatrix
        Translate:
            x: dp(40) * self.slide
    canvas.after:
        PopMatrix
    BoxLayout:
        size_hint_y: None
        height: max(dp(22), title_lbl.height)
        spacing: dp(10)
        Icon:
            name: root.icon
            tone: root.tone
        Text:
            id: title_lbl
            text: root.title
            role: 'h3'
        IconButton:
            icon: 'x'
            size: dp(26), dp(26)
            on_release: root.parent and root.parent.parent and root.parent.parent.dismiss(root)
    Text:
        text: root.message
        role: 'small'
        tone: 'muted'
        opacity: 1 if root.message else 0
        height: self.texture_size[1] if root.message else 0
        padding: [dp(32), 0, 0, 0]
    AnchorLayout:
        anchor_x: 'left'
        size_hint_y: None
        height: dp(34) if root.action_text else 0
        opacity: 1 if root.action_text else 0
        padding: [dp(32), 0, 0, 0]
        AppButton:
            text: root.action_text
            variant: 'subtle'
            compact: True
            disabled: not root.action_text
            on_release: root.action_cb() if root.action_cb else None

<Tooltip>:
    font_name: 'InterMedium'
    font_size: sp(11.5)
    color: app.theme.text
    size_hint: None, None
    canvas.before:
        Color:
            rgba: app.theme.shadow
        BoxShadow:
            pos: self.pos
            size: self.size
            offset: 0, -dp(2)
            blur_radius: dp(10)
            border_radius: [dp(6)] * 4
        Color:
            rgba: app.theme.card
        SmoothRoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(6)]
        Color:
            rgba: app.theme.border
        SmoothLine:
            rounded_rectangle: (self.x, self.y, self.width, self.height, dp(6))
            width: dp(1)

<AppModal>:
    background: ''
    background_color: 0, 0, 0, 0
    overlay_color: app.theme.scrim
"""

Builder.load_string(KV)
