"""
ui/theme.py
───────────
iHealth design system: colour palettes, typography, spacing, radii, motion.

Every component binds its colours to ``app.theme.<token>`` in KV, so switching
theme updates the whole interface.  Theme changes cross-fade (all colour
properties are animated together) unless "reduce motion" is on.

Visual identity — "calm clinical precision"
  * Dark : deep ink-navy surfaces, hairline borders, one teal-cyan accent.
  * Light: warm paper background, white cards, ink text, deeper teal accent.
  Both palettes were designed separately (the light theme is not an inversion).
"""

from __future__ import annotations

import sys
from pathlib import Path

from kivy.animation import Animation
from kivy.clock import Clock
from kivy.core.text import LabelBase
from kivy.event import EventDispatcher
from kivy.metrics import dp, sp
from kivy.properties import BooleanProperty, ColorProperty, NumericProperty, StringProperty
from kivy.utils import get_color_from_hex as hexc

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

# ── Typography ──────────────────────────────────────────────────────────────
FONT_BODY = "Inter"
FONT_MEDIUM = "InterMedium"
FONT_DISPLAY = "InterDisplay"
FONT_ICONS = "Icons"

TYPE = {                       # role → (font, size in sp)
    "display": (FONT_DISPLAY, 34),
    "h1": (FONT_DISPLAY, 24),
    "h2": (FONT_MEDIUM, 17),
    "h3": (FONT_MEDIUM, 15),
    "body": (FONT_BODY, 14),
    "small": (FONT_BODY, 13),
    "caption": (FONT_BODY, 12),
    "overline": (FONT_MEDIUM, 11),
    "metric": (FONT_DISPLAY, 30),
    "metric_sm": (FONT_DISPLAY, 22),
}

# ── Spacing (4-px grid), radii, sizes ──────────────────────────────────────
S1, S2, S3, S4, S5, S6, S8 = (dp(v) for v in (4, 8, 12, 16, 20, 24, 32))
R_CARD = dp(16)
R_CONTROL = dp(10)
R_SMALL = dp(6)
SIDEBAR_W = dp(236)
RAIL_W = dp(76)
HEADER_H = dp(76)
CONTROL_H = dp(40)

# ── Palettes ───────────────────────────────────────────────────────────────
DARK = {
    "bg": "#0B1220",
    "sidebar": "#0D1525",
    "card": "#121A2B",
    "card_hover": "#172236",
    "inset": "#0E1626",
    "border": "#1E293D",
    "divider": "#1A2437",
    "text": "#E8EDF5",
    "muted": "#8592A8",
    "faint": "#56627A",
    "accent": "#2DD4BF",
    "accent_hover": "#5EEAD4",
    "accent_ink": "#052620",
    "accent_soft": "#2DD4BF24",
    "success": "#4ADE80",
    "success_soft": "#4ADE8022",
    "warning": "#FBBF24",
    "warning_soft": "#FBBF2422",
    "danger": "#F87171",
    "danger_soft": "#F8717122",
    "info": "#60A5FA",
    "info_soft": "#60A5FA22",
    "violet": "#A78BFA",
    "chart_grid": "#1B2538",
    "shadow": "#00000073",
    "scrim": "#050A14B3",
    "control": "#18223A",
    "control_hover": "#1E2A45",
}

LIGHT = {
    "bg": "#F6F4EF",
    "sidebar": "#FBFAF7",
    "card": "#FFFFFF",
    "card_hover": "#FCFBF8",
    "inset": "#F3F1EB",
    "border": "#E7E3DA",
    "divider": "#EEEAE2",
    "text": "#0F1A2E",
    "muted": "#5E6878",
    "faint": "#9AA1AD",
    "accent": "#0E9F8E",
    "accent_hover": "#0B8577",
    "accent_ink": "#FFFFFF",
    "accent_soft": "#0E9F8E1C",
    "success": "#16A34A",
    "success_soft": "#16A34A1A",
    "warning": "#C27803",
    "warning_soft": "#D977061C",
    "danger": "#DC2626",
    "danger_soft": "#DC26261A",
    "info": "#2563EB",
    "info_soft": "#2563EB1A",
    "violet": "#7C3AED",
    "chart_grid": "#EEEAE3",
    "shadow": "#0F1A2E1F",
    "scrim": "#0F1A2E66",
    "control": "#F1EEE8",
    "control_hover": "#E9E5DD",
}

PALETTES = {"dark": DARK, "light": LIGHT}

# Avatar colours for profiles (shared by both themes)
AVATAR_COLORS = {
    "teal": "#14B8A6", "blue": "#3B82F6", "violet": "#8B5CF6",
    "rose": "#F43F5E", "amber": "#F59E0B", "slate": "#64748B",
}


def mix(a, b, t: float):
    """Linear blend of two RGBA colours (used for hover/press transitions)."""
    t = max(0.0, min(1.0, float(t)))
    return [a[i] + (b[i] - a[i]) * t for i in range(4)]


def alpha(color, a: float):
    return [color[0], color[1], color[2], a]


def register_fonts() -> None:
    """Register the bundled fonts with Kivy (idempotent)."""
    LabelBase.register(FONT_BODY, fn_regular=str(FONT_DIR / "Inter-Regular.ttf"),
                       fn_bold=str(FONT_DIR / "Inter-SemiBold.ttf"))
    LabelBase.register(FONT_MEDIUM, fn_regular=str(FONT_DIR / "Inter-Medium.ttf"),
                       fn_bold=str(FONT_DIR / "Inter-SemiBold.ttf"))
    LabelBase.register(FONT_DISPLAY, fn_regular=str(FONT_DIR / "InterDisplay-SemiBold.ttf"),
                       fn_bold=str(FONT_DIR / "InterDisplay-SemiBold.ttf"))
    LabelBase.register(FONT_ICONS, fn_regular=str(FONT_DIR / "lucide.ttf"))


def system_prefers_light() -> bool:
    """Windows 10/11 'app mode' setting; other systems default to dark."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return bool(value)
    except OSError:
        return False


# One ColorProperty per colour token, created from the dark palette.
_ColorTokens = type("_ColorTokens", (EventDispatcher,),
                    {k: ColorProperty(hexc(v)) for k, v in DARK.items()})


class ThemeManager(_ColorTokens):
    """Holds the live colour tokens.  KV rules bind to these properties."""

    mode = StringProperty("dark")          # resolved: "dark" | "light"
    preference = StringProperty("dark")    # user choice: "dark" | "light" | "system"
    reduce_motion = BooleanProperty(False)
    # Incremented (at most once per frame) whenever any colour changes; KV
    # expressions that compute colours with helper functions bind to it.
    rev = NumericProperty(0)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._anim = None
        self._bump = Clock.create_trigger(self._do_bump, -1)
        self.bind(**{k: self._on_token for k in DARK})

    def _on_token(self, *_):
        self._bump()

    def _do_bump(self, *_):
        self.rev += 1

    @property
    def animate(self) -> bool:
        return not self.reduce_motion

    def apply(self, preference: str, animate: bool = True) -> None:
        self.preference = preference
        resolved = preference
        if preference == "system":
            resolved = "light" if system_prefers_light() else "dark"
        if resolved not in PALETTES:
            resolved = "dark"
        target = {k: hexc(v) for k, v in PALETTES[resolved].items()}
        if self._anim is not None:
            self._anim.cancel(self)
        self.mode = resolved
        if animate and self.animate:
            self._anim = Animation(duration=0.35, transition="out_quad", **target)
            self._anim.start(self)
        else:
            for k, v in target.items():
                setattr(self, k, v)

    def color(self, token: str):
        return list(getattr(self, token))

    def tone(self, tone: str):
        """Main colour for a semantic tone name."""
        return self.color({"good": "success", "ok": "success", "warn": "warning",
                           "bad": "danger", "neutral": "muted"}.get(tone, tone))


def font_size(role: str) -> float:
    return sp(TYPE[role][1])
