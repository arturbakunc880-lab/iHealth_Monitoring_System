"""
ui/dialogs.py
─────────────
Modal dialogs shared by several screens: distance calibration, blink
calibration (Phase 3) and the 20-20-20 break overlay.
"""

from __future__ import annotations

from kivy.animation import Animation
from kivy.app import App
from kivy.metrics import dp
from kivy.uix.anchorlayout import AnchorLayout
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.widget import Widget

from ui.components import (AppButton, AppModal, Badge, Card, IconChip, ProgressRing, Text,
                           TextField, TextHug)


def open_calibration_dialog():
    app = App.get_running_app()
    modal = AppModal(size_hint=(None, None), size=(dp(480), dp(390)))
    card = Card(padding=dp(26), spacing=dp(14))
    head = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(12))
    head.add_widget(IconChip(icon="ruler", tone="accent", size_px=dp(40)))
    head.add_widget(Text(text="Calibrate distance", role="h2", pos_hint={"center_y": 0.5}))
    card.add_widget(head)
    card.add_widget(Text(
        text=("Sit facing the camera, measure the distance from your eyes to the screen "
              "with a ruler or tape measure, and enter it below. Keep your head still "
              "for about two seconds while iHealth measures your face."),
        role="small", tone="muted"))
    card.add_widget(Text(text="Distance from your eyes to the screen (cm)", role="caption",
                         tone="muted"))
    field = TextField(text="50", input_filter="float", hint_text="20 – 150")
    card.add_widget(field)
    error = Text(text="", role="caption", tone="danger")
    card.add_widget(error)
    card.add_widget(Widget())
    row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(10))
    row.add_widget(Widget())
    cancel = AppButton(text="Cancel", variant="ghost")
    start = AppButton(text="Start calibration", icon="crosshair", variant="primary")
    row.add_widget(cancel)
    row.add_widget(start)
    card.add_widget(row)
    modal.add_widget(card)

    def do_start(*_):
        try:
            app.session.start_calibration(float(field.text or 0))
        except ValueError as exc:
            error.text = str(exc)
            return
        modal.dismiss()
        app.notify("Calibrating…", "Hold still and look at the screen.", "info", icon_name="crosshair",
                   remember=False)
        if app.shell.current != "live":
            app.navigate("live")

    start.bind(on_release=do_start)
    cancel.bind(on_release=lambda *_: modal.dismiss())
    field.bind(on_text_validate=do_start)
    modal.open()
    field.focus = True
    return modal


class BreakOverlay(AppModal):
    """Full-window 20-20-20 break experience with an animated countdown ring."""

    def __init__(self, total_seconds: float, **kwargs):
        super().__init__(size_hint=(None, None), size=(dp(460), dp(500)), auto_dismiss=False, **kwargs)
        self.total = max(1.0, float(total_seconds))
        card = Card(padding=dp(32), spacing=dp(18))
        top = AnchorLayout(size_hint_y=None, height=dp(26))
        top.add_widget(Badge(text="20-20-20 break", tone="accent", pulse=True))
        card.add_widget(top)

        ring_box = AnchorLayout(size_hint_y=None, height=dp(210))
        self.ring = ProgressRing(size_hint=(None, None), size=(dp(196), dp(196)),
                                 thickness=dp(12), smooth=False)
        inner = BoxLayout(orientation="vertical", size_hint=(None, None), size=(dp(150), dp(86)),
                          pos_hint={"center_x": 0.5, "center_y": 0.5})
        self.number = TextHug(text="20", role="display", pos_hint={"center_x": 0.5})
        self.number.font_size = dp(52)
        inner.add_widget(self.number)
        inner.add_widget(TextHug(text="seconds", role="caption", tone="muted",
                                 pos_hint={"center_x": 0.5}))
        self.ring.add_widget(inner)
        ring_box.add_widget(self.ring)
        card.add_widget(ring_box)

        title = Text(text="Rest your eyes", role="h1", halign="center")
        card.add_widget(title)
        card.add_widget(Text(
            text="Look at something about 6 metres (20 feet) away and let your eyes relax. "
                 "Monitoring is paused during the break.",
            role="small", tone="muted", halign="center"))
        card.add_widget(Widget())
        row = BoxLayout(size_hint_y=None, height=dp(40))
        row.add_widget(Widget())
        skip = AppButton(text="Skip break", icon="skip-forward", variant="secondary")
        skip.bind(on_release=lambda *_: App.get_running_app().session.skip_break())
        row.add_widget(skip)
        row.add_widget(Widget())
        card.add_widget(row)
        self.add_widget(card)
        self._remaining = None

    def update(self, remaining: int):
        self.number.text = str(max(0, remaining))
        if self._remaining is None:
            # Start one continuous linear sweep for the whole remaining time.
            self.ring.shown = remaining / self.total
            app = App.get_running_app()
            if app.theme.animate:
                Animation(shown=0.0, d=max(0.1, remaining), t="linear").start(self.ring)
            self._remaining = remaining
        if not App.get_running_app().theme.animate:
            self.ring.shown = remaining / self.total


# ── Personal blink calibration (Phase 3) ────────────────────────────────────

def open_blink_calibration_dialog():
    """Two-step blink calibration: look normally (4 s), then blink 3 times."""
    from kivy.clock import Clock
    from ui.components import MeterBar

    app = App.get_running_app()
    modal = AppModal(size_hint=(None, None), size=(dp(500), dp(420)), auto_dismiss=False)
    card = Card(padding=dp(26), spacing=dp(12))
    head = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(12))
    head.add_widget(IconChip(icon="eye", tone="violet", size_px=dp(40)))
    head.add_widget(Text(text="Calibrate blink detection", role="h2", pos_hint={"center_y": 0.5}))
    card.add_widget(head)
    intro = Text(text=("Everyone's eyes open a little differently. iHealth measures your "
                       "normal eye opening and how far your eyes close when you blink, so "
                       "partial blinks and complete blinks are told apart for you.\n\n"
                       "1.  Look at the screen normally for 4 seconds.\n"
                       "2.  Then blink fully 3 times, about one second apart.\n\n"
                       "Sit as you normally do, facing the camera, with your face well lit."),
                 role="small", tone="muted", markup=False)
    card.add_widget(intro)
    status = Text(text="", role="h3", halign="center")
    bar = MeterBar(tone="violet", bar_height=dp(8))
    detail = Text(text="", role="caption", tone="muted", halign="center")
    card.add_widget(Widget())
    card.add_widget(status)
    card.add_widget(bar)
    card.add_widget(detail)
    row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(10))
    row.add_widget(Widget())
    close = AppButton(text="Cancel", variant="ghost")
    start = AppButton(text="Start", icon="play", variant="primary")
    row.add_widget(close)
    row.add_widget(start)
    card.add_widget(row)
    modal.add_widget(card)
    state = {"ev": None, "running": False}

    snap = app.session.snapshot()
    if not snap.landmark_mode:
        status.text = "Landmark tracking is not active"
        detail.text = ("Blink calibration needs MediaPipe eye tracking. Basic (Haar) detection "
                       "is in use — see Settings › About for the reason.")
        start.disabled = True

    def tick(_dt):
        s = app.session.snapshot()
        bar.value = s.blink_cal_progress
        if s.blink_cal_phase == "open":
            status.text = "Look at the screen normally…"
            detail.text = "Measuring your normal eye opening"
        elif s.blink_cal_phase == "blink":
            status.text = f"Now blink fully — {min(s.blink_cal_seen, 3)} of 3"
            detail.text = "Close your eyes completely each time, then open them normally"
        elif s.blink_cal_phase == "done":
            cal = app.session.blink_calibration
            status.text = "Calibration complete"
            status.tone = "success"
            if cal is not None:
                detail.text = (f"Normal openness  L {cal.left.baseline:.3f} · R {cal.right.baseline:.3f}   "
                               f"closed  L {cal.left.closed:.3f} · R {cal.right.closed:.3f}  (EAR)")
            finish(ok=True)
        elif s.blink_cal_phase == "failed":
            status.text = "Calibration not successful"
            status.tone = "warning"
            detail.text = s.blink_cal_message
            finish(ok=False)

    def finish(ok: bool):
        if state["ev"] is not None:
            state["ev"].cancel()
            state["ev"] = None
        state["running"] = False
        close.text = "Done" if ok else "Close"
        start.text = "Recalibrate" if ok else "Try again"
        start.disabled = False
        if ok:
            app.notify("Blink calibration complete", "Blink detection now uses your personal thresholds.",
                       "success", icon_name="eye")

    def do_start(*_):
        status.tone = "text"
        app.session.start_blink_calibration()
        state["running"] = True
        start.disabled = True
        close.text = "Cancel"
        if state["ev"] is None:
            state["ev"] = Clock.schedule_interval(tick, 0.1)

    def do_close(*_):
        if state["running"]:
            app.session.cancel_blink_calibration()
        if state["ev"] is not None:
            state["ev"].cancel()
        modal.dismiss()

    start.bind(on_release=do_start)
    close.bind(on_release=do_close)
    modal.open()
    return modal
