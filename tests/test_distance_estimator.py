"""Distance formula, calibration, smoothing and warning hysteresis."""

import pytest

from features.distance_estimator import (DistanceCalibration, DistanceEstimator,
                                         estimate_distance_cm)
from utils.config import DistanceConfig


def test_s4_formula_with_default_calibration():
    cal = DistanceCalibration.default(DistanceConfig())
    # S4: 60 cm × 200 px / 200 px = 60 cm (on the 640-px reference frame)
    assert estimate_distance_cm(200, 640, cal) == pytest.approx(60.0)
    assert estimate_distance_cm(300, 640, cal) == pytest.approx(40.0)
    assert estimate_distance_cm(0, 640, cal) == 0.0


def test_resolution_normalisation():
    cal = DistanceCalibration.default(DistanceConfig())
    # Same physical distance on a 1280-px frame → face is twice as wide in px.
    assert estimate_distance_cm(400, 1280, cal) == pytest.approx(60.0)


def test_smoothing_rejects_single_frame_outlier():
    est = DistanceEstimator()
    t = 0.0
    for _ in range(10):
        t += 0.033
        est.update(200, 640, now=t)
    assert est.current_distance == pytest.approx(60.0)
    t += 0.033
    est.update(100, 640, now=t)              # one bad detection (=120 cm)
    assert est.current_distance == pytest.approx(60.0, abs=0.5)


def test_invalid_range_ignored():
    est = DistanceEstimator()
    assert est.update(5, 640, now=0.0) is None        # 2400 cm → detection error


def test_resets_after_face_lost():
    est = DistanceEstimator()
    est.update(200, 640, now=0.0)
    assert est.update(None, 640, now=0.5) == pytest.approx(60.0)   # brief loss: keep
    assert est.update(None, 640, now=2.0) is None                    # long loss: reset


def test_too_close_hysteresis():
    est = DistanceEstimator(DistanceConfig(median_window=1, ema_alpha=1.0))
    cal = est.calibration
    width_for = lambda cm: cal.reference_distance_cm * cal.reference_width_px / cm
    est.update(width_for(39), 640, now=0.0)
    assert est.too_close
    est.update(width_for(41), 640, now=0.1)           # inside hysteresis band
    assert est.too_close
    est.update(width_for(44), 640, now=0.2)
    assert not est.too_close


def test_calibration_success():
    est = DistanceEstimator(DistanceConfig(calibration_samples=10))
    est.start_calibration(50)
    for i in range(10):
        est.update(250 + (i % 3), 640, now=i * 0.03)
    assert est.calibration_state == "done"
    assert est.calibration.calibrated
    assert est.calibration.reference_distance_cm == 50
    assert est.calibration.reference_width_px == pytest.approx(251, abs=1)
    est.update(251, 640, now=1.0)
    assert est.current_distance == pytest.approx(50, abs=0.5)


def test_calibration_rejected_when_unstable():
    est = DistanceEstimator(DistanceConfig(calibration_samples=10))
    est.start_calibration(50)
    for i in range(10):
        est.update(150 if i % 2 else 300, 640, now=i * 0.03)
    assert est.calibration_state == "failed"
    assert not est.calibration.calibrated


def test_calibration_distance_validated():
    est = DistanceEstimator()
    with pytest.raises(ValueError):
        est.start_calibration(5)


def test_calibration_roundtrip_dict():
    cal = DistanceCalibration(55, 230.5, 640, True, "2026-11-18T10:00:00")
    assert DistanceCalibration.from_dict(cal.to_dict()) == cal
