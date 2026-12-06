"""
ui/style_helpers.py
───────────────────
Colour helper functions used by KV rules.  They take the theme plus
``theme.rev`` (only so KV re-evaluates when colours change).
"""

from __future__ import annotations

from ui.theme import mix


TONE_TOKENS = {
    "accent": ("accent", "accent_soft"),
    "success": ("success", "success_soft"),
    "good": ("success", "success_soft"),
    "warning": ("warning", "warning_soft"),
    "warn": ("warning", "warning_soft"),
    "danger": ("danger", "danger_soft"),
    "bad": ("danger", "danger_soft"),
    "info": ("info", "info_soft"),
    "neutral": ("muted", "control"),
    "violet": ("violet", "accent_soft"),
}


def tone_fg(th, _rev, tone):
    return list(getattr(th, TONE_TOKENS.get(tone, ("muted",))[0]))


def tone_bg(th, _rev, tone):
    return list(getattr(th, TONE_TOKENS.get(tone, ("muted", "control"))[1]))


def text_color(th, _rev, tone):
    if tone in ("text", "muted", "faint", "accent"):
        return list(getattr(th, tone))
    return tone_fg(th, _rev, tone)


def button_colors(th, _rev, variant, hover_t, pressed):
    """Returns (background, foreground, border) for a button state."""
    press = 1.0 if pressed else 0.0
    if variant == "primary":
        bg = mix(th.accent, th.accent_hover, max(hover_t * 0.8, press))
        return bg, list(th.accent_ink), [0, 0, 0, 0]
    if variant == "danger":
        bg = mix(th.danger_soft, [*th.danger[:3], 0.28], max(hover_t, press))
        return bg, list(th.danger), [0, 0, 0, 0]
    if variant == "ghost":
        bg = mix([*th.control[:3], 0], th.control, max(hover_t, press))
        return bg, mix(th.muted, th.text, hover_t), [0, 0, 0, 0]
    if variant == "subtle":
        bg = mix(th.accent_soft, [*th.accent[:3], 0.22], max(hover_t, press))
        return bg, list(th.accent), [0, 0, 0, 0]
    bg = mix(th.control, th.control_hover, max(hover_t, press))     # secondary
    return bg, list(th.text), mix(th.border, th.faint, hover_t * 0.5)
