"""Evaluation-runner bookkeeping with a stub pipeline; no video/ML quality claims."""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


@pytest.fixture
def runner(tmp_path, monkeypatch):
    script = Path(__file__).resolve().parents[1] / "scripts" / "evaluate_real_identity.py"
    spec = importlib.util.spec_from_file_location("real_identity_runner_under_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    samples = []
    for identifier in ("first", "second"):
        source = tmp_path / f"{identifier}.avi"
        source.write_bytes(f"fake fixture {identifier}".encode())
        samples.append({"id": identifier, "file": source.name,
                        "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                        "polygon": [[0, 0], [1, 0], [1, 1], [0, 1]]})
    plan = {"settings": {"dwell_seconds": 5, "motion_threshold": .025, "sample_fps": 5,
                         "detector_confidence": .4, "device": "cpu"}, "samples": samples}
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan))
    return module, path, plan


@pytest.mark.parametrize("defect", ["hash", "setting", "unknown_sample"])
def test_invalid_frozen_plan_fails_before_creating_run(runner, defect):
    module, path, plan = runner
    selected = None
    if defect == "hash":
        plan["samples"][1]["sha256"] = "0" * 64
    elif defect == "setting":
        plan["settings"]["per_video_threshold"] = 1
    else:
        selected = ["not_in_plan"]
    path.write_text(json.dumps(plan))
    with pytest.raises(ValueError):
        module.load_plan(path, selected)
    assert not (module.ROOT / "data").exists()


def test_serial_run_preserves_failure_and_zero_events_is_not_an_identity_pass(runner, monkeypatch):
    from ylg import pipeline

    module, path, _ = runner
    calls = []

    def stub(source, output, config, progress):
        calls.append(source.stem)
        if source.stem == "first":
            raise RuntimeError("deliberate inference failure fixture")
        return {"source_sha256": module.sha256(source), "events": [], "raw_events": [],
                "processed_frames": 0, "duration_seconds": 0, "model": {"stub": True}}

    monkeypatch.setattr(pipeline, "run_video", stub)
    assert module.main(["--plan", str(path), "--phase", "trial"]) == 1
    assert calls == ["first", "second"]
    phase = module.ROOT / "data" / "outputs" / module.STUDY / "trial"
    attempts = json.loads((phase / "attempts.json").read_text())
    assert [attempt["status"] for attempt in attempts] == ["failed", "completed"]
    assert (phase / "first" / "failure.txt").is_file()
    assert attempts[1]["identity_assessment"]["status"] == "insufficient_qualified_raw_episodes"
    assert attempts[1]["identity_assessment"]["identity_pass"] is None
    assert (phase / "plan.json").read_bytes() == path.read_bytes()
    with pytest.raises(ValueError, match="overwrite"):
        module.main(["--plan", str(path), "--phase", "trial"])
    assert calls == ["first", "second"]


def test_two_raw_events_require_target_mapping_instead_of_automatic_pass(runner):
    module, _, _ = runner
    assessment = module.identity_assessment(2)
    assert assessment["status"] == "awaiting_manual_target_mapping"
    assert assessment["identity_pass"] is None


def test_code_changed_during_run_invalidates_result_and_stops_remaining_inputs(runner, monkeypatch):
    from ylg import pipeline

    module, path, _ = runner
    code = module.ROOT / "ylg" / "engine.py"
    code.parent.mkdir()
    code.write_text("before")
    calls = []

    def stub(source, output, config, progress):
        calls.append(source.stem)
        code.write_text("after")
        return {"source_sha256": module.sha256(source)}

    monkeypatch.setattr(pipeline, "run_video", stub)
    assert module.main(["--plan", str(path), "--phase", "changed"]) == 1
    assert calls == ["first"]
    phase = module.ROOT / "data" / "outputs" / module.STUDY / "changed"
    attempt = json.loads((phase / "first" / "attempt.json").read_text())
    assert attempt["status"] == "failed"
    assert "changed during inference" in attempt["error"]
