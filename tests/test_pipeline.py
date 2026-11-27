"""Real tiny media verifies time handling without downloading or loading a model."""
from __future__ import annotations

import subprocess
import threading

import cv2
import pytest

from scripts.normalize_video import normalize_video
from ylg import pipeline


def make_video(path, *, variable=False, rate="25", frames=20):
    executable = pipeline.ffmpeg_executable()
    assert executable, "The pinned imageio-ffmpeg dependency supplies FFmpeg for media tests."
    command = [executable, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
               f"color=c=blue:s=64x64:r={rate}", "-frames:v", str(frames), "-an"]
    if variable:
        # Ten frames at 25 fps, a 1.6 second timestamp gap, then ten more.
        command += ["-vf", "setpts=if(lt(N\\,10)\\,N\\,N+40)/(25*TB)", "-fps_mode", "vfr"]
    command += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(command, check=True, capture_output=True)
    return path


def check_capture(path, cancel=None):
    capture = cv2.VideoCapture(str(path))
    assert capture.isOpened()
    try:
        return pipeline._check_cfr_capture(
            capture, capture.get(cv2.CAP_PROP_FPS), int(capture.get(cv2.CAP_PROP_FRAME_COUNT)),
            cancel, lambda *args: None)
    finally:
        capture.release()


def test_vfr_fails_before_loading_a_model_or_writing_evidence(tmp_path, monkeypatch):
    source = make_video(tmp_path / "variable.mp4", variable=True)

    class ForbiddenDetector:
        def __init__(self, *args, **kwargs):
            pytest.fail("VFR must be rejected before constructing the detector.")

    monkeypatch.setattr(pipeline, "VehicleDetector", ForbiddenDetector)
    output = tmp_path / "result"
    with pytest.raises(ValueError, match="переменную частоту кадров"):
        pipeline.run_video(source, output, {}, lambda update: None)
    assert not (output / "report.json").exists()
    assert not (output / "annotated.mp4").exists()
    assert not (output / "observations.jsonl").exists()
    assert not list((output / "clips").glob("*.mp4"))


@pytest.mark.parametrize("rate", ["25", "30000/1001"])
def test_real_cfr_including_fractional_rate_passes(tmp_path, rate):
    source = make_video(tmp_path / "constant.mp4", rate=rate, frames=35)
    assert check_capture(source) == 35


def test_preflight_cancel_does_not_continue_decoding(tmp_path):
    source = make_video(tmp_path / "constant.mp4")
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(pipeline.ProcessingCancelled):
        check_capture(source, cancel)


def test_explicit_normalization_produces_accepted_copy_and_preserves_source(tmp_path):
    source = make_video(tmp_path / "variable.mp4", variable=True)
    original = source.read_bytes()
    output = normalize_video(source, tmp_path / "constant.mp4")
    assert check_capture(output) > 20  # the timestamp gap is represented by held frames
    assert source.read_bytes() == original
    assert output.with_suffix(".normalization.json").exists()
    with pytest.raises(ValueError, match="не перезаписываются"):
        normalize_video(source, source)


def test_missing_repeated_timestamps_are_not_replaced_by_guessed_fps():
    with pytest.raises(ValueError, match="временные метки"):
        pipeline._checked_cfr_timestamp(0, 1, 25, previous=0)


@pytest.mark.parametrize("visible, expected_events", [(False, 0), (True, 1)])
def test_quality_gates_events_but_preserves_raw_observations(tmp_path, monkeypatch, visible, expected_events):
    """A constant detection on unreadable footage must not become evidence.

    This is a pipeline contract test with synthetic detections, not ML accuracy.
    The textured positive control ensures the gate doesn't suppress all events.
    """
    import json
    import numpy as np
    import supervision as sv

    source = tmp_path / "fixture.mp4"
    writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*"mp4v"), 10, (320, 240))
    frame = (np.random.default_rng(51).integers(20, 235, (240, 320, 3), dtype=np.uint8)
             if visible else np.zeros((240, 320, 3), dtype=np.uint8))
    for _ in range(30):
        writer.write(frame)
    writer.release()

    class SyntheticDetector:
        def __init__(self, *args): pass
        def load(self): return self
        def predict(self, frame):
            return sv.Detections(xyxy=np.array([[80, 100, 120, 150]], dtype=float),
                                 confidence=np.array([0.95]), class_id=np.array([3]))
        def metadata(self): return {"name": "synthetic test fixture; not ML"}

    monkeypatch.setattr(pipeline, "VehicleDetector", SyntheticDetector)
    result = pipeline.run_video(source, tmp_path / "out", {"dwell_seconds": 1}, lambda update: None)
    assert len(result["events"]) == expected_events
    assert result["quality"]["status"] == ("ok" if visible else "not_evaluated")
    assert result["quality"]["evaluated_seconds"] == (3 if visible else 0)
    rows = [json.loads(line) for line in (tmp_path / "out/observations.jsonl").read_text().splitlines()]
    assert any(row["tracks"] for row in rows)
    assert all(row["quality"]["usable"] == visible for row in rows)


def test_pipeline_links_id_change_and_keeps_original_fragments(tmp_path, monkeypatch):
    """Exercise output files and time accounting across a controlled ID break."""
    import json
    import numpy as np
    import supervision as sv
    import trackers

    source = tmp_path / "identity-break.avi"
    writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*"FFV1"), 10, (320, 240))
    frame = np.random.default_rng(72).integers(20, 235, (240, 320, 3), dtype=np.uint8)
    for _ in range(40):
        writer.write(frame)
    writer.release()

    class SyntheticDetector:
        def __init__(self, *args): pass
        def load(self): return self
        def predict(self, frame):
            return sv.Detections(xyxy=np.array([[70, 90, 150, 180]], dtype=float),
                                 confidence=np.array([.95]), class_id=np.array([3]))
        def metadata(self): return {"name": "synthetic fixture; not ML"}

    class IdentityBreakTracker:
        def __init__(self, **kwargs): pass
        def update(self, detections, timestamp):
            detections.tracker_id = np.array([1 if timestamp < 2 else 99])
            return detections

    monkeypatch.setattr(pipeline, "VehicleDetector", SyntheticDetector)
    monkeypatch.setattr(trackers, "ByteTrackTracker", IdentityBreakTracker)
    output = tmp_path / "out"
    result = pipeline.run_video(source, output, {"dwell_seconds": 1}, lambda update: None)
    assert len(result["raw_events"]) == 2
    assert len(result["events"]) == 1
    linked = result["events"][0]
    assert linked["raw_track_ids"] == [1, 99]
    assert linked["observed_stationary_seconds"] == pytest.approx(3.6)
    assert linked["duration_seconds"] == pytest.approx(3.8)
    assert linked["observation_gaps"] == [{"start_seconds": 1.8, "end_seconds": 2.0}]
    assert json.loads((output / "raw-events.json").read_text()) == result["raw_events"]
    assert json.loads((output / "association.json").read_text())["linked_event_count"] == 1
    assert (output / linked["clip_path"]).is_file()
    assert (output / linked["thumbnail_path"]).is_file()
