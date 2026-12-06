"""Shared pytest setup: project root on sys.path, isolated data dir, helpers."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    """Never touch the real %APPDATA%\\iHealth during tests."""
    monkeypatch.setenv("IHEALTH_DATA_DIR", str(tmp_path / "appdata"))
    yield tmp_path / "appdata"


class FakeClock:
    """Deterministic monotonic + wall clock for tests (test-only helper)."""

    def __init__(self, mono: float = 1000.0, wall: float = 1_700_000_000.0):
        self.mono_value = mono
        self.wall_offset = wall - mono

    def mono(self) -> float:
        return self.mono_value

    def wall(self) -> float:
        return self.mono_value + self.wall_offset

    def advance(self, seconds: float) -> float:
        self.mono_value += seconds
        return self.mono_value


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def db(tmp_path):
    from database.database_manager import DatabaseManager
    manager = DatabaseManager(tmp_path / "test.db")
    yield manager
    manager.close()
