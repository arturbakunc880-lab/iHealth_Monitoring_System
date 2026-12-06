"""
utils/paths.py
──────────────
Resolves where iHealth stores its runtime data.

* Windows : %APPDATA%\\iHealth            (e.g. C:\\Users\\<you>\\AppData\\Roaming\\iHealth)
* Others  : $XDG_DATA_HOME/iHealth or ~/.local/share/iHealth
* Override: set the environment variable IHEALTH_DATA_DIR (portable installs,
            automated tests).

Storing data outside the project folder means it survives re-installing or
re-cloning the project and avoids write-permission problems when the project
lives in a protected folder (e.g. Program Files).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR_NAME = "iHealth"

# Project root (folder containing main.py)
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# S4 stored its history here; S5 migrates it once into the database.
LEGACY_STATS_FILE = PROJECT_ROOT / "data" / "stats.json"


def user_data_dir() -> Path:
    """Return (and create) the per-user data directory."""
    override = os.environ.get("IHEALTH_DATA_DIR")
    if override:
        base = Path(override)
    elif sys.platform.startswith("win"):
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        base = Path(appdata) / APP_DIR_NAME
    else:
        xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        base = Path(xdg) / APP_DIR_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def database_path() -> Path:
    return user_data_dir() / "ihealth.db"


def backups_dir() -> Path:
    path = user_data_dir() / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def documents_dir() -> Path:
    """The user's Documents folder (home folder if it does not exist)."""
    docs = Path.home() / "Documents"
    return docs if docs.is_dir() else Path.home()
