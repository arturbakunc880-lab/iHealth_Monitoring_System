"""
utils/video_source.py
─────────────────────
Prerecorded video as a camera replacement — **presentation demo mode only**.

:class:`VideoFileSource` has the same interface as
:class:`utils.camera_manager.CameraManager` (open / read / release /
is_open / status / message), so the camera worker can process a recorded
clip with exactly the same detection pipeline.  Frames are delivered at the
video's own speed (not as fast as possible) and the clip loops.

Measurements from a demo video are always labelled "RECORDED DEMO VIDEO" in
the UI and are never written to the database (see MonitoringSession.demo).

:func:`demo_videos_dir` is where recordings made with the in-app recorder are
saved and where the demo picker looks for clips.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from utils.camera_manager import CameraStatus

VIDEO_EXTENSIONS = (".mp4", ".avi", ".mov", ".mkv", ".m4v", ".wmv")


def demo_videos_dir() -> Path:
    from utils.paths import documents_dir
    path = documents_dir() / "iHealth Demo Videos"
    return path


def list_demo_videos() -> list[Path]:
    d = demo_videos_dir()
    if not d.is_dir():
        return []
    files = [p for p in d.iterdir() if p.suffix.lower() in VIDEO_EXTENSIONS and p.is_file()]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


class VideoFileSource:
    """Plays a video file in real time, looping, with a camera-like interface."""

    def __init__(self, path: str | Path, loop: bool = True, clock=time.monotonic):
        self.path = Path(path)
        self.loop = loop
        self._clock = clock
        self._cap: Optional[cv2.VideoCapture] = None
        self.status = CameraStatus.NOT_STARTED
        self.message = ""
        self.backend_name = "video file"
        self.fps = 30.0
        self.frame_count = 0
        self._start: Optional[float] = None
        self._index = 0
        self.loops = 0

    @property
    def is_open(self) -> bool:
        return self._cap is not None and self._cap.isOpened()

    def open(self) -> bool:
        self.release()
        if not self.path.is_file():
            self.status = CameraStatus.UNAVAILABLE
            self.message = f"Demo video not found: {self.path}"
            return False
        cap = cv2.VideoCapture(str(self.path))
        if not cap.isOpened():
            self.status = CameraStatus.UNAVAILABLE
            self.message = f"Cannot play demo video {self.path.name} (unsupported format?)"
            return False
        fps = cap.get(cv2.CAP_PROP_FPS)
        self.fps = fps if fps and 1 <= fps <= 120 else 30.0
        self.frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        self._cap = cap
        self._start = None
        self._index = 0
        self.status = CameraStatus.RUNNING
        self.message = ""
        return True

    def read(self) -> Optional[np.ndarray]:
        """Next frame when it is due (real-time pacing); loops at the end."""
        if not self.is_open:
            return None
        now = self._clock()
        if self._start is None:
            self._start = now
        due = self._start + self._index / self.fps
        if now < due:
            time.sleep(min(0.05, due - now))
        ok, frame = self._cap.read()   # type: ignore[union-attr]
        if not ok or frame is None:
            if not self.loop:
                self.release()
                self.status = CameraStatus.STOPPED
                self.message = "Demo video finished"
                return None
            self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)   # type: ignore[union-attr]
            self.loops += 1
            self._start = self._clock()
            self._index = 0
            ok, frame = self._cap.read()   # type: ignore[union-attr]
            if not ok:
                self.status = CameraStatus.LOST
                self.message = "Demo video could not be read"
                return None
        self._index += 1
        # Skip ahead if processing is slower than the video (keeps real time).
        behind = int((self._clock() - self._start) * self.fps) - self._index
        if behind > 2 and self.frame_count:
            for _ in range(min(behind, 10)):
                if not self._cap.grab():   # type: ignore[union-attr]
                    break
                self._index += 1
        return frame

    def release(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except cv2.error:
                pass
            self._cap = None
        if self.status == CameraStatus.RUNNING:
            self.status = CameraStatus.STOPPED


class ClipRecorder:
    """Records raw camera frames to an MP4 for later use as a demo video."""

    def __init__(self, path: Path, seconds: float, fps: float, size: tuple[int, int]):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.seconds = seconds
        self._writer = cv2.VideoWriter(str(self.path), cv2.VideoWriter_fourcc(*"mp4v"),
                                       max(5.0, min(60.0, fps)), size)
        if not self._writer.isOpened():
            raise OSError(f"Cannot create video file {self.path}")
        self._t0: Optional[float] = None
        self.frames = 0
        self.size = size

    def write(self, frame: np.ndarray, now: float) -> bool:
        """Write one frame; returns False when the recording is finished."""
        if self._t0 is None:
            self._t0 = now
        if frame.shape[1] != self.size[0] or frame.shape[0] != self.size[1]:
            frame = cv2.resize(frame, self.size)
        self._writer.write(frame)
        self.frames += 1
        return now - self._t0 < self.seconds

    def remaining(self, now: float) -> float:
        return self.seconds if self._t0 is None else max(0.0, self.seconds - (now - self._t0))

    def close(self) -> None:
        self._writer.release()
