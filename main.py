"""
main.py
───────
Entry point for iHealth Eye Health Monitor.

Run with (Windows):
    python main.py
"""

from __future__ import annotations

import logging
import os
import sys

# ── Ensure project root is on sys.path so package imports resolve ─────────
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# ── No console (started from the desktop shortcut with pythonw.exe) ───────
# sys.stdout / sys.stderr are None then, and Kivy's logging crashes on them.
# Send all output to a log file in the iHealth data folder instead.
if sys.stdout is None or sys.stderr is None:
    from utils.paths import user_data_dir
    _log_dir = user_data_dir()
    _log_dir.mkdir(parents=True, exist_ok=True)
    _log_file = open(_log_dir / "ihealth.log", "w", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or _log_file
    sys.stderr = sys.stderr or _log_file

# ── Kivy environment tweaks (must happen BEFORE kivy imports) ─────────────
os.environ.setdefault("KIVY_NO_CONSOLELOG", "0")
# os.environ["KIVY_LOG_LEVEL"] = "warning"   # quieter terminal


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    # Kivy turns right-clicks (and touchpad two-finger taps / pinches) into
    # simulated touches drawn as red dots that stay on screen.  Turn that off.
    from kivy.config import Config
    Config.set("input", "mouse", "mouse,disable_multitouch")

    from camera_app import iHealthApp   # imported here so env vars apply first
    iHealthApp().run()


if __name__ == "__main__":
    main()
