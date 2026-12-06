"""
ui/screens/live.py
──────────────────
Live Monitoring: large mirrored camera preview with minimal face/eye
geometry, and real-time panels for distance, blink rate, per-eye status and
tracking quality.

Phase 3: with MediaPipe landmark tracking every eye shows its state
(open / partly closed / closed), openness in % of *your* normal opening and
the raw Eye Aspect Ratio.  A scrolling openness graph shows the personal
thresholds and each detected blink.  Values that are not measured reliably
are shown as "Not measured" / "—", never as numbers.  With the Haar fallback
the screen shows the basic open/not-detected status as before.

In demo mode (prerecorded video) a large "RECORDED DEMO VIDEO" label is shown
on the preview and in the header.
"""

from __future__ import annotations

from collections import deque

from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.widget import Widget

from ui.charts import Chart, make_series
from ui.components import (AppButton, Badge, Card, EmptyState, IconChip, LinearGauge, MeterBar,
                           RoundedPreview, SegmentedControl, Text, TextHug)
from ui.dialogs import open_blink_calibration_dialog, open_calibration_dialog
from ui.eye_widgets import EyeStatusTile, OpennessGraph
from ui.screens.base import AppScreen, card_title


class EyeTile(Card):
    def __init__(self, title: str, icon_name: str, **kwargs):
        super().__init__(orientation="horizontal", padding=dp(14), spacing=dp(12), **kwargs)
        self.chip = IconChip(icon=icon_name, tone="neutral", size_px=dp(36),
                             pos_hint={"center_y": 0.5})
        self.add_widget(self.chip)
        col = BoxLayout(orientation="vertical", spacing=dp(2), padding=[0, dp(4)])
        col.add_widget(Text(text=title, role="caption", tone="muted", wrap=False))
        self.value = Text(text="—", role="h3", wrap=False)
        col.add_widget(self.value)
        self.add_widget(col)

    def set(self, text: str, tone: str):
        self.value.text = text
        self.chip.tone = tone


class LiveScreen(AppScreen):
    def __init__(self, **kwargs):
        super().__init__(name="live", title="Live Monitoring", nav_icon="scan-face", **kwargs)

    def build(self):
        self.bpm_history: deque = deque(maxlen=120)
        self._last_hist_t = 0.0
        row = BoxLayout(orientation="horizontal", spacing=dp(20), size_hint_y=None, height=dp(640))
        self.row = row

        # ── Left: preview + eye tiles ─────────────────────────────────────
        left = BoxLayout(orientation="vertical", spacing=dp(16))
        pcard = Card(padding=dp(10))
        stage = FloatLayout()
        self.preview = RoundedPreview(fit="contain", radius=dp(12), size_hint=(1, 1),
                                      pos_hint={"x": 0, "y": 0})
        stage.add_widget(self.preview)
        self.empty = EmptyState(icon="video-off", title="Camera unavailable",
                                text="Waiting for a camera…", size_hint=(0.8, 0.6),
                                pos_hint={"center_x": 0.5, "center_y": 0.55})
        stage.add_widget(self.empty)
        self.retry = AppButton(text="Reconnect camera", icon="refresh-cw",
                               pos_hint={"center_x": 0.5, "y": 0.16})
        self.retry.bind(on_release=lambda *_: self.app.worker.request_camera())
        stage.add_widget(self.retry)

        self.live_badge = Badge(text="Live", tone="success", pulse=True,
                                pos_hint={"x": 0.025, "top": 0.965})
        stage.add_widget(self.live_badge)
        self.demo_badge = Badge(text="RECORDED DEMO VIDEO · not live", tone="warning", dot=False,
                                opacity=0, pos_hint={"center_x": 0.5, "top": 0.965})
        stage.add_widget(self.demo_badge)
        self.warn_badge = Badge(text="", tone="warning", dot=False, opacity=0,
                                pos_hint={"center_x": 0.5, "y": 0.13})
        stage.add_widget(self.warn_badge)
        self.info_badge = Badge(text="", tone="neutral", dot=False,
                                pos_hint={"x": 0.025, "y": 0.035})
        stage.add_widget(self.info_badge)
        self.dist_badge = Badge(text="", tone="neutral", dot=False,
                                pos_hint={"right": 0.975, "y": 0.035})
        stage.add_widget(self.dist_badge)
        self.view_toggle = SegmentedControl(options=[("distance", "Distance"), ("blink", "Blink")],
                                            value="distance", pos_hint={"right": 0.975, "top": 0.965})
        self.view_toggle.bind(on_select=lambda _w, v: self.app.set_view_mode(v))
        stage.add_widget(self.view_toggle)
        self.blink_flash = Badge(text="Blink", tone="violet", dot=False, opacity=0,
                                 pos_hint={"center_x": 0.5, "top": 0.885})
        stage.add_widget(self.blink_flash)
        self.cal_box = BoxLayout(orientation="vertical", size_hint=(0.5, None), height=dp(46),
                                 pos_hint={"center_x": 0.5, "y": 0.06}, spacing=dp(6), opacity=0)
        self.cal_text = Text(text="Calibrating — hold still", role="caption", halign="center")
        self.cal_bar = MeterBar(tone="accent")
        self.cal_box.add_widget(self.cal_text)
        self.cal_box.add_widget(self.cal_bar)
        stage.add_widget(self.cal_box)
        pcard.add_widget(stage)
        left.add_widget(pcard)

        tiles = BoxLayout(size_hint_y=None, height=dp(92), spacing=dp(16))
        self.t_face = EyeTile("Tracking", "scan-face")
        self.t_left = EyeStatusTile("Left eye")
        self.t_right = EyeStatusTile("Right eye")
        for t in (self.t_face, self.t_left, self.t_right):
            tiles.add_widget(t)
        left.add_widget(tiles)
        row.add_widget(left)

        # ── Right: metrics column ────────────────────────────────────────
        right = BoxLayout(orientation="vertical", spacing=dp(16), size_hint_x=None, width=dp(340))
        self.side = right

        dcard = Card(spacing=dp(6), size_hint_y=None, height=dp(192))
        self.d_status = Badge(text="—", tone="neutral")
        dcard.add_widget(card_title("Screen distance", right=self.d_status))
        val = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        self.d_value = TextHug(text="—", role="metric")
        val.add_widget(self.d_value)
        val.add_widget(TextHug(text="cm", role="small", tone="muted", pos_hint={"y": 0.1}))
        val.add_widget(Widget())
        dcard.add_widget(val)
        self.gauge = LinearGauge(minimum=20, maximum=100)
        dcard.add_widget(self.gauge)
        scale = BoxLayout(size_hint_y=None, height=dp(14))
        for t in ("20", "40", "60", "80", "100 cm"):
            scale.add_widget(Text(text=t, role="caption", tone="faint", wrap=False,
                                  halign="left" if t == "20" else ("right" if "cm" in t else "center")))
        dcard.add_widget(scale)
        foot = BoxLayout(size_hint_y=None, height=dp(34), spacing=dp(8))
        self.d_cal = Text(text="", role="caption", tone="muted")
        foot.add_widget(self.d_cal)
        cal_btn = AppButton(text="Calibrate", icon="crosshair", variant="subtle", compact=True,
                            pos_hint={"center_y": 0.5})
        cal_btn.bind(on_release=lambda *_: open_calibration_dialog())
        foot.add_widget(cal_btn)
        dcard.add_widget(foot)
        right.add_widget(dcard)

        bcard = Card(spacing=dp(4), size_hint_y=None, height=dp(226))
        self.b_total = Badge(text="0 blinks", tone="violet", dot=False)
        bcard.add_widget(card_title("Blink rate", "Rolling 60-second window", right=self.b_total))
        val = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        self.b_value = TextHug(text="—", role="metric")
        val.add_widget(self.b_value)
        val.add_widget(TextHug(text="/ min", role="small", tone="muted", pos_hint={"y": 0.1}))
        val.add_widget(Widget())
        bcard.add_widget(val)
        self.spark = Chart(sparkline=True, size_hint_y=None, height=dp(34))
        bcard.add_widget(self.spark)
        self.b_caption = Text(text="", role="caption", tone="muted", wrap=False)
        bcard.add_widget(self.b_caption)
        self.b_detail = Text(text="", role="caption", tone="faint", wrap=False)
        bcard.add_widget(self.b_detail)
        right.add_widget(bcard)

        tcard = Card(spacing=dp(6))
        self.cal_badge = Badge(text="Not calibrated", tone="warning", dot=False)
        tcard.add_widget(card_title("Eye tracking", "Openness · last 8 s", right=self.cal_badge))
        self.graph = OpennessGraph(size_hint_y=None, height=dp(64))
        tcard.add_widget(self.graph)
        legend = BoxLayout(size_hint_y=None, height=dp(14), spacing=dp(10))
        for txt, tone in (("● blink", "violet"), ("● partial", "warning"), ("● rejected", "danger"),
                          ("- - closed", "violet")):
            legend.add_widget(TextHug(text=txt, role="caption", tone=tone))
        legend.add_widget(Widget())
        tcard.add_widget(legend)
        trow = BoxLayout(size_hint_y=None, height=dp(18))
        trow.add_widget(Text(text="Detection quality", role="caption", tone="muted", wrap=False))
        self.t_stab = TextHug(text="—", role="caption")
        trow.add_widget(self.t_stab)
        tcard.add_widget(trow)
        self.stab_bar = MeterBar(tone="success")
        tcard.add_widget(self.stab_bar)
        self.t_issue = Text(text="", role="caption", tone="muted", wrap=False)
        tcard.add_widget(self.t_issue)
        self.t_meta = Text(text="", role="caption", tone="faint", wrap=False)
        tcard.add_widget(self.t_meta)
        tcard.add_widget(Widget())
        brow = BoxLayout(size_hint_y=None, height=dp(34), spacing=dp(8))
        self.b_cal = AppButton(text="Calibrate", icon="eye", variant="subtle", compact=True)
        self.b_cal.bind(on_release=lambda *_: open_blink_calibration_dialog())
        brow.add_widget(self.b_cal)
        tcard.add_widget(brow)
        right.add_widget(tcard)
        row.add_widget(right)
        self.content.add_widget(row)

    def on_content_width(self, width):
        self.side.width = dp(340) if width > dp(1100) else dp(300)

    def on_size(self, *_):
        # Fill the visible height (page is scrollable on very small windows).
        self.row.height = max(dp(700), self.height - dp(44))

    def set_view(self, mode: str):
        self.view_toggle.value = mode

    # ── live updates ───────────────────────────────────────────────────────

    def on_frame(self):
        self.preview.refresh()

    def on_packet(self, packet):
        import time as _t
        s = packet.snapshot
        cfg = self.app.config_obj
        has_frame = packet.frame_rgb is not None

        self.preview.texture = self.app.frame_texture if has_frame else None
        self.empty.opacity = 0 if has_frame else 1
        self.retry.opacity = 0 if has_frame else 1
        self.retry.disabled = has_frame
        if not has_frame:
            self.empty.text = packet.camera_message or packet.detector_error or "Starting camera…"
        self.live_badge.opacity = 1 if has_frame else 0
        self.view_toggle.opacity = 1 if has_frame else 0
        if has_frame:
            h, w = packet.frame_rgb.shape[:2]
            self.info_badge.text = f"{packet.detector_name.upper()} · {packet.fps:.0f} fps · {w}×{h}"
        self.info_badge.opacity = 1 if has_frame else 0
        self.dist_badge.opacity = 1 if (has_frame and s.distance_cm) else 0
        if s.distance_cm:
            self.dist_badge.text = f"{s.distance_cm:.0f} cm"
            self.dist_badge.tone = "danger" if s.too_close else "neutral"
        self.blink_flash.opacity = 1 if s.blink_flash else 0

        calibrating = s.calibration_state == "collecting"
        self.cal_box.opacity = 1 if calibrating else 0
        self.cal_bar.value = s.calibration_progress

        # Tracking status + eyes
        det = packet.detection
        status = s.tracking_status
        status_text = {
            "tracking": ("Tracking", "success"), "learning": ("Learning…", "info"),
            "unreliable": ("Unreliable", "warning"), "no_face": ("No face", "neutral"),
            "paused": ("Paused", "neutral"), "calibrating": ("Calibrating", "accent"),
            "basic": ("Basic mode", "warning"),
        }.get(status, (status, "neutral"))
        if not has_frame:
            status_text = ("No camera", "danger")
        self.t_face.set(*status_text)
        if s.landmark_mode:
            self.t_left.show(s.left_eye_state, s.left_openness, s.left_ear, True)
            self.t_right.show(s.right_eye_state, s.right_openness, s.right_ear, True)
        else:
            left_txt = right_txt = "—"
            if det is not None and det.face_box is not None:
                fx = det.face_box[0] + det.face_box[2] / 2
                lf = any(ex + ew / 2 < fx for (ex, _ey, ew, _eh) in det.eye_boxes)
                rf = any(ex + ew / 2 >= fx for (ex, _ey, ew, _eh) in det.eye_boxes)
                il, ir = (lf, rf) if self.app.worker.mirror else (rf, lf)
                left_txt = "Open" if il else "Not detected"
                right_txt = "Open" if ir else "Not detected"
            self.t_left.show("", None, None, False, left_txt)
            self.t_right.show("", None, None, False, right_txt)

        # Demo / reliability banners on the preview
        demo = packet.source == "demo"
        self.demo_badge.opacity = 1 if demo else 0
        self.live_badge.opacity = 1 if (has_frame and not demo) else 0
        warn = ""
        if has_frame and not s.break_active:
            if status == "unreliable":
                warn = f"Measurements unreliable — {s.tracking_message}"
            elif status == "no_face" and s.landmark_mode:
                warn = "No face — measurements paused"
            elif status == "learning":
                warn = "Learning your normal eye openness…"
            elif s.blink_cal_phase in ("open", "blink"):
                warn = s.blink_cal_message
        self.warn_badge.text = warn
        self.warn_badge.opacity = 1 if warn else 0
        self.warn_badge.tone = "info" if status in ("learning",) or s.blink_cal_phase in ("open", "blink") else "warning"

        # Distance
        if s.distance_cm is None:
            self.d_value.text = "—"
            self.gauge.value = -1
            self.d_status.text, self.d_status.tone = ("Paused", "neutral") if s.break_active else ("No reading", "neutral")
        else:
            self.d_value.text = f"{s.distance_cm:.0f}"
            self.gauge.value = s.distance_cm
            near = s.distance_cm < cfg.distance.too_close_cm + 10
            self.d_status.text, self.d_status.tone = (
                ("Too close", "danger") if s.too_close else ("A little close", "warning") if near
                else ("Comfortable", "success"))
        tc = cfg.distance.too_close_cm
        self.gauge.zones = [(20, tc, "danger"), (tc, tc + 10, "warning"), (tc + 10, 100, "success")]
        self.d_cal.text = ("Calibrated for you" if s.distance_calibrated
                           else "Uncalibrated — default face size")

        # Blink rate + sparkline (1 sample / s)
        now = _t.monotonic()
        if now - self._last_hist_t >= 1.0:
            self._last_hist_t = now
            self.bpm_history.append(s.bpm)
            self.spark.series = [make_series("BPM", list(self.bpm_history), "violet", "line")]
            self.spark.labels = [""] * len(self.bpm_history)
        self.b_value.text = "—" if s.bpm is None else f"{s.bpm:.1f}"
        self.b_total.text = f"{s.total_blinks} blinks"
        if s.break_active:
            self.b_caption.text = "Paused during the break"
        elif s.bpm is None:
            self.b_caption.text = (f"Measuring… {int(s.bpm_observed_secs)} of 15 s observed"
                                   if s.present else "Paused while you're away")
        else:
            self.b_caption.text = f"Based on {int(s.bpm_observed_secs)} s of observation · last 2 min shown"
        if s.landmark_mode:
            last = f"Last blink {s.last_blink_ms} ms" if s.last_blink_ms else "No blink yet"
            self.b_detail.text = f"{last} · {s.partial_blinks} partial · {s.long_closures} long closures"
        else:
            self.b_detail.text = "Basic detection: open/closed only"

        # Eye tracking card
        bc = cfg.blink
        self.graph.set_data(packet.trace, packet.markers, bc.closed_openness, bc.reopen_openness)
        if not s.landmark_mode:
            self.cal_badge.text, self.cal_badge.tone = "Basic detection", "warning"
        elif s.blink_calibrated:
            self.cal_badge.text, self.cal_badge.tone = "Calibrated", "success"
        else:
            self.cal_badge.text, self.cal_badge.tone = "Not calibrated", "warning"
        q = s.detection_quality
        if q is None or not has_frame:
            self.stab_bar.value = 0
            self.t_stab.text = "—"
        else:
            self.stab_bar.value = q
            self.stab_bar.tone = "success" if q >= 0.75 else "warning" if q >= 0.45 else "danger"
            self.t_stab.text = f"{q * 100:.0f}%"
        if s.quality_issues:
            self.t_issue.text = " · ".join(s.quality_issues[:2])
            self.t_issue.tone = "warning"
        elif s.landmark_mode and has_frame:
            self.t_issue.text = (f"Face found in {packet.tracking_stability * 100:.0f}% of recent frames"
                                 + (" · zoomed (far face)" if packet.zoomed else ""))
            self.t_issue.tone = "muted"
        else:
            self.t_issue.text = packet.detector_notice or ""
            self.t_issue.tone = "warning" if packet.detector_notice else "muted"
        cam = packet.camera_status.value.replace("_", " ")
        src = f"demo: {packet.source_name}" if packet.source == "demo" else f"camera {cam}"
        self.t_meta.text = (f"{packet.detector_name} · {packet.fps:.0f} fps · "
                            f"{packet.processing_ms:.0f} ms/frame · {src}")
        self.b_cal.disabled = not s.landmark_mode or packet.source == "demo"
