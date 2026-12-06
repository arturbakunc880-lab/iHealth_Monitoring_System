"""
features/distance_estimator.py
──────────────────────────────
Face-to-screen distance estimation, calibration and smoothing.

Formula (unchanged from S4 ``DistanceMode``)
--------------------------------------------
The apparent face width shrinks proportionally with distance (pinhole model):

    distance = reference_distance × reference_width_px / current_width_px

S5 improvements (Phase 2)
-------------------------
* **User calibration**: the user sits at a measured distance and iHealth
  records the median face width over ~30 frames.  Calibrations with too much
  variation (moving head, unstable detection) are rejected.
* **Resolution independence**: widths are normalised to the frame width used
  during calibration, so changing camera resolution does not break it.
* **Smoothing**: rolling median (removes single-frame outliers from the Haar
  detector) followed by an exponential moving average (removes jitter).
* **Hysteresis** on the "too close" warning so it does not flicker around
  the threshold.
* **Sanity range**: impossible values (detection errors) are ignored.

The result is still an *estimate*: face width differs between people, which
is exactly why per-user calibration matters.
"""

from __future__ import annotations

import statistics
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Optional

from utils.config import DistanceConfig


@dataclass
class DistanceCalibration:
    reference_distance_cm: float
    reference_width_px: float
    reference_frame_width_px: int
    calibrated: bool = False            # False → S4 default constants
    created_at: str = ""

    @classmethod
    def default(cls, cfg: DistanceConfig) -> "DistanceCalibration":
        return cls(
            reference_distance_cm=cfg.default_reference_distance_cm,
            reference_width_px=cfg.default_reference_width_px,
            reference_frame_width_px=cfg.default_reference_frame_width_px,
            calibrated=False,
        )

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "DistanceCalibration":
        return cls(
            reference_distance_cm=float(data["reference_distance_cm"]),
            reference_width_px=float(data["reference_width_px"]),
            reference_frame_width_px=int(data["reference_frame_width_px"]),
            calibrated=bool(data.get("calibrated", True)),
            created_at=str(data.get("created_at", "")),
        )


def estimate_distance_cm(
    face_width_px: float, frame_width_px: int, calibration: DistanceCalibration
) -> float:
    """Apply the S4 focal-length formula with resolution normalisation."""
    if face_width_px <= 0 or frame_width_px <= 0:
        return 0.0
    normalised_width = face_width_px * (calibration.reference_frame_width_px / frame_width_px)
    return (calibration.reference_distance_cm * calibration.reference_width_px) / normalised_width


class DistanceEstimator:
    """Turns per-frame face widths into a smoothed distance estimate."""

    def __init__(
        self,
        config: Optional[DistanceConfig] = None,
        calibration: Optional[DistanceCalibration] = None,
    ):
        self.config = config or DistanceConfig()
        self.calibration = calibration or DistanceCalibration.default(self.config)

        self._raw: deque[float] = deque(maxlen=self.config.median_window)
        self._ema: Optional[float] = None
        self._last_seen: Optional[float] = None
        self._too_close = False

        # Calibration capture state
        self.calibration_state = "idle"     # idle | collecting | done | failed
        self.calibration_message = ""
        self._cal_target_cm = 0.0
        self._cal_samples: list[float] = []
        self._cal_frame_width = 0

    # ──────────────────────────────────────────────────────────────────────
    # Measurement
    # ──────────────────────────────────────────────────────────────────────

    def update(
        self, face_width_px: Optional[float], frame_width_px: int, now: Optional[float] = None
    ) -> Optional[float]:
        """
        Feed one frame's face width (None if no face).  Returns the smoothed
        distance in cm, or None when no recent valid measurement exists.
        """
        now = time.monotonic() if now is None else now

        if face_width_px is None or face_width_px <= 0:
            if self._last_seen is None or now - self._last_seen > self.config.reset_after_seconds:
                self._clear_smoothing()
            return self.current_distance

        if self.calibration_state == "collecting":
            self._collect_calibration_sample(face_width_px, frame_width_px)

        raw = estimate_distance_cm(face_width_px, frame_width_px, self.calibration)
        if not (self.config.min_valid_cm <= raw <= self.config.max_valid_cm):
            return self.current_distance        # detection error → ignore

        self._last_seen = now
        self._raw.append(raw)
        median = statistics.median(self._raw)
        if self._ema is None:
            self._ema = median
        else:
            a = self.config.ema_alpha
            self._ema = a * median + (1 - a) * self._ema
        self._update_too_close(self._ema)
        return self.current_distance

    @property
    def current_distance(self) -> Optional[float]:
        return None if self._ema is None else round(self._ema, 1)

    @property
    def too_close(self) -> bool:
        return self._ema is not None and self._too_close

    def _update_too_close(self, distance: float) -> None:
        threshold = self.config.too_close_cm
        if self._too_close:
            if distance > threshold + self.config.too_close_hysteresis_cm:
                self._too_close = False
        elif distance < threshold:
            self._too_close = True

    def _clear_smoothing(self) -> None:
        self._raw.clear()
        self._ema = None
        self._too_close = False

    # ──────────────────────────────────────────────────────────────────────
    # Calibration
    # ──────────────────────────────────────────────────────────────────────

    def start_calibration(self, known_distance_cm: float) -> None:
        """Begin collecting face widths while the user sits at a known distance."""
        if not (20.0 <= known_distance_cm <= 150.0):
            raise ValueError("Calibration distance must be between 20 and 150 cm.")
        self._cal_target_cm = float(known_distance_cm)
        self._cal_samples = []
        self._cal_frame_width = 0
        self.calibration_state = "collecting"
        self.calibration_message = "Hold still and look at the screen…"

    def cancel_calibration(self) -> None:
        if self.calibration_state == "collecting":
            self.calibration_state = "idle"
            self.calibration_message = "Calibration cancelled."

    @property
    def calibration_progress(self) -> float:
        if self.calibration_state != "collecting":
            return 1.0 if self.calibration_state == "done" else 0.0
        return len(self._cal_samples) / self.config.calibration_samples

    def _collect_calibration_sample(self, face_width_px: float, frame_width_px: int) -> None:
        if self._cal_frame_width and frame_width_px != self._cal_frame_width:
            # Resolution changed mid-capture → restart collection.
            self._cal_samples = []
        self._cal_frame_width = frame_width_px
        self._cal_samples.append(float(face_width_px))
        if len(self._cal_samples) >= self.config.calibration_samples:
            self._finish_calibration()

    def _finish_calibration(self) -> None:
        widths = self._cal_samples
        mean = statistics.fmean(widths)
        variation = statistics.pstdev(widths) / mean if mean > 0 else 1.0
        if variation > self.config.calibration_max_variation:
            self.calibration_state = "failed"
            self.calibration_message = (
                f"Calibration failed: face size varied {variation:.0%}. "
                "Keep your head still, improve lighting and try again."
            )
            return
        self.calibration = DistanceCalibration(
            reference_distance_cm=self._cal_target_cm,
            reference_width_px=round(statistics.median(widths), 2),
            reference_frame_width_px=self._cal_frame_width,
            calibrated=True,
            created_at=datetime.now().isoformat(timespec="seconds"),
        )
        self._clear_smoothing()
        self.calibration_state = "done"
        self.calibration_message = (
            f"Calibrated at {self._cal_target_cm:.0f} cm "
            f"(face width {self.calibration.reference_width_px:.0f} px)."
        )
