"""
utils/config.py
───────────────
Central place for every tunable constant in iHealth.

S4 kept its constants spread over five modules.  They are collected here as
small dataclasses so that

* every feature receives its settings explicitly (easy to test),
* later phases can load/save user overrides (Settings screen, profiles),
* the README "Configuration" table has a single source of truth.

The default values intentionally match S4 wherever S4 had a value.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class BlinkConfig:
    # A closure shorter than this is treated as detection noise (S4: 70 ms).
    min_close_duration: float = 0.07
    # A closure longer than this is not a blink but a deliberate/long closure
    # (S4: 600 ms).  Long closures are counted separately for later phases.
    max_close_duration: float = 0.60
    # Rolling window used for blinks-per-minute (S4: 60 s).
    window_seconds: float = 60.0
    # BPM is reported only after this much *observed* time inside the window,
    # otherwise a single early blink would extrapolate to a huge rate (bug B1).
    min_observation_seconds: float = 15.0
    # If two consecutive eye-state updates are further apart than this, the
    # time in between is treated as "not observed" (face lost, paused, break).
    max_update_gap: float = 0.5

    # ── Phase 3: landmark (EAR) blink detection ─────────────────────────
    # Thresholds are on *normalised openness*:
    #   openness = (EAR − closed_EAR) / (baseline_EAR − closed_EAR)
    # 1.0 = your normal open eye, 0.0 = fully closed.  Baseline and closed EAR
    # come from the personal blink calibration (or are learned automatically).
    event_start_openness: float = 0.60    # a closing movement starts below this
    closed_openness: float = 0.30         # eye counts as fully closed below this
    reopen_openness: float = 0.75         # the eye must reopen above this (hysteresis)
    # Fast blinking: after a full closure, reopening above this and closing fully
    # again starts a new blink even if ``reopen_openness`` was never reached.
    split_reopen_openness: float = 0.60
    # Without calibration the closed EAR is assumed to be this share of the baseline.
    default_closed_ratio: float = 0.12
    # Rolling baseline: this percentile of open-eye EAR over the last N seconds.
    baseline_window_seconds: float = 8.0
    baseline_percentile: float = 75.0
    # Learning period before counting starts (no calibration yet).
    learning_seconds: float = 2.0
    # The adaptive baseline may drift only this far from the calibrated one.
    baseline_drift_limit: float = 0.30
    # Minimum quality (0..1) of a frame for blink decisions.
    min_quality: float = 0.45
    # Landmark loss up to this long inside a blink is tolerated; longer → event discarded.
    max_gap_in_event: float = 0.15
    # A closing movement that never closes fully and lasts longer than this is
    # treated as a gaze change (looking down), not a blink.
    max_partial_event_seconds: float = 0.9
    # Head rotation (degrees) during a blink above which the event is rejected.
    max_pose_change_in_event: float = 20.0
    # Minimum time between the end of one blink and the start of the next.
    refractory_seconds: float = 0.08


@dataclass
class DistanceConfig:
    # S4 calibration defaults (used until the user calibrates).
    default_reference_distance_cm: float = 60.0
    default_reference_width_px: float = 200.0
    # Frame width the S4 defaults were tuned for (typical 640-px webcam frame).
    default_reference_frame_width_px: int = 640
    # Warning threshold (S4: 40 cm) and hysteresis band to stop flicker.
    too_close_cm: float = 40.0
    too_close_hysteresis_cm: float = 3.0
    # Smoothing: rolling median over N raw readings, then exponential average.
    median_window: int = 7
    ema_alpha: float = 0.35
    # Forget smoothing history if the face is lost for longer than this.
    reset_after_seconds: float = 1.0
    # Calibration capture: number of face-width samples to collect.
    calibration_samples: int = 30
    # Reject calibration if face width varies more than this (coefficient of variation).
    calibration_max_variation: float = 0.12
    # Sanity range for estimates (outside → ignored as detection error).
    min_valid_cm: float = 15.0
    max_valid_cm: float = 200.0


@dataclass
class BreakConfig:
    # 20-20-20 rule (S4 values).
    work_interval_seconds: float = 20 * 60
    break_duration_seconds: float = 20
    # Being away from the screen this long counts as a natural rest and
    # restarts the 20-minute work timer (not recorded as a 20-20-20 break).
    natural_break_reset_seconds: float = 5 * 60


@dataclass
class PresenceConfig:
    # The user is considered "away" when no face has been seen for this long.
    away_after_seconds: float = 5.0


@dataclass
class CameraConfig:
    camera_index: int = 0
    # Requested capture resolution (driver may choose something else).
    frame_width: int = 640
    frame_height: int = 480
    target_fps: int = 30
    # Retry interval when the camera is missing or disconnected.
    reopen_interval_seconds: float = 3.0
    # Consecutive failed reads before the camera is considered lost.
    max_failed_reads: int = 30


@dataclass
class PersistenceConfig:
    # How often the running session is flushed to the database (S4: 10 s).
    save_interval_seconds: float = 10.0
    # How often a measurement sample (distance / BPM / presence) is stored.
    sample_interval_seconds: float = 1.0


@dataclass
class AppConfig:
    blink: BlinkConfig = field(default_factory=BlinkConfig)
    distance: DistanceConfig = field(default_factory=DistanceConfig)
    breaks: BreakConfig = field(default_factory=BreakConfig)
    presence: PresenceConfig = field(default_factory=PresenceConfig)
    camera: CameraConfig = field(default_factory=CameraConfig)
    persistence: PersistenceConfig = field(default_factory=PersistenceConfig)
