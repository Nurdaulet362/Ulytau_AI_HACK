"""Synthetic background geometry checks; these are not real-camera accuracy metrics."""

import cv2
import numpy as np
import pytest

from ylg.quality import CameraQuality


def textured_background():
    rng = np.random.default_rng(372)
    gray = rng.integers(25, 225, (360, 640), dtype=np.uint8)
    gray = cv2.GaussianBlur(gray, (5, 5), 0.9)
    # Different-scale edges make deterministic LK/RANSAC checks less dependent
    # on a particular OpenCV corner ordering than a repeating checkerboard.
    for _ in range(50):
        x, y = int(rng.integers(10, 625)), int(rng.integers(10, 345))
        cv2.circle(gray, (x, y), int(rng.integers(3, 9)), int(rng.integers(30, 225)), -1)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


def primed_quality():
    frame = textured_background()
    guard = CameraQuality(sample_fps=5)
    for index in range(6):
        record = guard.check(frame, index / 5)
    assert record["usable"] is True
    assert guard.reference is not None
    return guard, frame


def test_stable_background_is_usable_with_a_moving_masked_vehicle():
    background = textured_background()
    guard = CameraQuality(sample_fps=5)
    records = []
    for index in range(12):
        frame = background.copy()
        x = 30 + index * 30
        box = [x, 180, x + 110, 260]
        cv2.rectangle(frame, (box[0], box[1]), (box[2], box[3]), (20, 40, 230), -1)
        records.append(guard.check(frame, index / 5, [box]))
    assert records[-1]["usable"] is True
    assert sum(record["usable"] for record in records) >= 8
    assert not any(record["reason"] in {"camera_moved", "camera_shake"} for record in records)
    assert guard.zone_invalid is False


@pytest.mark.parametrize("brightness", [0, 128])
def test_dark_or_uniform_frame_is_not_usable(brightness):
    guard = CameraQuality(sample_fps=5)
    frame = np.full((360, 640, 3), brightness, dtype=np.uint8)
    record = guard.check(frame, 0)
    assert record["usable"] is False
    assert record["reason"] == "low_visibility"
    assert guard.reference is None
    assert guard.summary(0.2)["evaluated_seconds"] == 0


def test_masking_all_textured_background_is_unverifiable_not_stable():
    guard = CameraQuality(sample_fps=5)
    record = guard.check(textured_background(), 0, [[0, 0, 640, 360]])
    assert record["usable"] is False
    assert record["reason"] == "background_unverifiable"
    assert guard.reference is None


def test_brightness_fade_does_not_poison_a_fixed_camera_reference():
    frame = textured_background()
    guard = CameraQuality(sample_fps=5)
    assert guard.check(np.zeros_like(frame), 0)["reason"] == "low_visibility"
    records = []
    for index, brightness in enumerate((0.4, 0.55, 0.7, 0.85, 1.0), start=1):
        faded = (frame.astype(np.float32) * brightness).astype(np.uint8)
        records.append(guard.check(faded, index / 5))
    assert records[-1]["usable"] is True
    assert sum(record["usable"] for record in records) >= 3
    assert not any(record["reason"] in {"camera_shake", "camera_moved"} for record in records)
    assert guard.zone_invalid is False


def test_cumulative_translation_invalidates_zone_and_remains_latched():
    guard, frame = primed_quality()
    records = []
    # Each 2 px step is below the per-frame shake limit, but the cumulative
    # movement relative to the ORIGINAL reference must invalidate the zone.
    for index in range(1, 13):
        transform = np.float32([[1, 0, index * 2], [0, 1, 0]])
        translated = cv2.warpAffine(frame, transform, (640, 360), borderMode=cv2.BORDER_REFLECT)
        records.append(guard.check(translated, 1 + index / 5))
    assert any(record["reason"] == "camera_moved" for record in records)
    assert guard.zone_invalid is True
    returned = guard.check(frame, 3.6)
    assert returned["usable"] is False
    assert returned["reason"] == "camera_moved"
    # An already invalidated zone must not become a mere darkness warning.
    black = guard.check(np.zeros_like(frame), 3.8)
    assert black["reason"] == "camera_moved"


@pytest.mark.parametrize("missing_pass", ["forward", "backward"])
def test_missing_optical_flow_is_gracefully_excluded(monkeypatch, missing_pass):
    guard, frame = primed_quality()
    reference = guard.reference.copy()
    calls = 0

    def flow(*args, **kwargs):
        nonlocal calls
        calls += 1
        if missing_pass == "forward" or calls == 2:
            return None, None, None
        points = args[2].copy()
        return points, np.ones((len(points), 1), dtype=np.uint8), np.zeros((len(points), 1), dtype=np.float32)

    monkeypatch.setattr(cv2, "calcOpticalFlowPyrLK", flow)
    record = guard.check(frame, 1.2)
    assert record["usable"] is False
    assert record["reason"] == "background_unverifiable"
    assert guard.zone_invalid is False
    np.testing.assert_array_equal(guard.reference, reference)


def test_optical_flow_error_is_gracefully_excluded(monkeypatch):
    guard, frame = primed_quality()

    def broken_flow(*args, **kwargs):
        raise cv2.error("Synthetic optical flow failure")

    monkeypatch.setattr(cv2, "calcOpticalFlowPyrLK", broken_flow)
    record = guard.check(frame, 1.2)
    assert record["usable"] is False
    assert record["reason"] == "background_unverifiable"
    assert guard.zone_invalid is False


def test_coverage_separates_usable_and_excluded_intervals():
    frame = textured_background()
    guard = CameraQuality(sample_fps=5)
    assert guard.check(frame, 0)["usable"] is True
    assert guard.check(np.zeros_like(frame), 0.2)["usable"] is False
    assert guard.check(frame, 0.4)["usable"] is True
    summary = guard.summary(0.6)
    assert summary["status"] == "limited"
    assert summary["evaluated_seconds"] == pytest.approx(0.4)
    assert summary["excluded_seconds"] == pytest.approx(0.2)
    assert summary["issues"][0]["code"] == "low_visibility"
    assert summary["issues"][0]["start_seconds"] == pytest.approx(0.2)
    assert summary["issues"][0]["end_seconds"] == pytest.approx(0.4)


def test_empty_run_does_not_claim_coverage():
    summary = CameraQuality(sample_fps=5).summary(2)
    assert summary["status"] == "not_evaluated"
    assert summary["evaluated_seconds"] == 0
    assert summary["excluded_seconds"] == 2


def test_missing_prefix_tail_and_long_sampling_gap_are_excluded():
    frame = textured_background()
    guard = CameraQuality(sample_fps=5)
    guard.check(frame, 0.4)
    guard.check(frame, 1.4)
    summary = guard.summary(2)
    assert summary["evaluated_seconds"] == pytest.approx(0.4)
    assert summary["excluded_seconds"] == pytest.approx(1.6)
    assert summary["evaluated_seconds"] + summary["excluded_seconds"] == pytest.approx(2)
    assert all(issue["code"] == "background_unverifiable" for issue in summary["issues"])
