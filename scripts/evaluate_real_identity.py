"""Run a frozen real-video identity plan serially; inference success is not an identity pass."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parent.parent
STUDY = "real-identity-20261127"
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")
REQUIRED_SETTINGS = {"dwell_seconds", "motion_threshold", "sample_fps", "detector_confidence", "device"}
OPTIONAL_SETTINGS = {"lost_grace_seconds"}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save_json(path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    temporary.replace(path)


def code_fingerprint():
    paths = sorted((ROOT / "ylg").glob("*.py"))
    paths += [ROOT / "scripts" / "evaluate_real_identity.py", ROOT / "requirements.lock"]
    return {str(path.relative_to(ROOT)): sha256(path) for path in paths if path.is_file()}


def load_plan(path, selected_ids=None):
    """Validate every selected input and setting before importing the pipeline."""
    from ylg.engine import DwellEngine, validate_polygon

    raw_plan = path.read_bytes()
    plan = json.loads(raw_plan)
    settings = plan.get("settings")
    if not isinstance(settings, dict) or not REQUIRED_SETTINGS <= settings.keys():
        raise ValueError(f"settings must declare {sorted(REQUIRED_SETTINGS)}")
    if settings.keys() - REQUIRED_SETTINGS - OPTIONAL_SETTINGS:
        raise ValueError("Unknown settings are forbidden; freeze all effective parameters explicitly.")
    if settings["device"] not in {"cpu", "mps", "cuda"}:
        raise ValueError("device must be cpu, mps or cuda")
    for name in REQUIRED_SETTINGS - {"device"} | OPTIONAL_SETTINGS:
        if name in settings and (isinstance(settings[name], bool) or not isinstance(settings[name], (int, float))
                                 or not math.isfinite(settings[name]) or settings[name] <= 0):
            raise ValueError(f"{name} must be a positive finite number")
    if not 0 < settings["sample_fps"] <= 30 or not .05 <= settings["detector_confidence"] <= 1:
        raise ValueError("sample_fps must be <=30 and detector_confidence must be 0.05..1")
    samples = plan.get("samples")
    if not isinstance(samples, list) or not samples:
        raise ValueError("samples must be a nonempty list")
    identifiers = [sample.get("id") for sample in samples]
    if any(not isinstance(name, str) or not SAFE_NAME.fullmatch(name) for name in identifiers):
        raise ValueError("Sample IDs must be simple letters, numbers, underscores or hyphens.")
    if len(set(identifiers)) != len(identifiers):
        raise ValueError("Sample IDs must be unique")
    if selected_ids is not None and (not selected_ids or set(selected_ids) - set(identifiers)):
        raise ValueError("--samples contains unknown IDs or selects no samples")
    selected = []
    for sample in samples:
        if selected_ids is not None and sample["id"] not in selected_ids:
            continue
        source = Path(sample.get("file", ""))
        if source.is_absolute():
            raise ValueError("Sample file must be relative to the repository root")
        source = (ROOT / source).resolve()
        if not source.is_relative_to(ROOT.resolve()) or not source.is_file():
            raise ValueError(f"Missing or external sample file: {sample.get('file')}")
        expected = sample.get("sha256", "")
        if not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected):
            raise ValueError(f"{sample['id']}: sha256 must be an explicit lowercase SHA-256")
        if sha256(source) != expected:
            raise ValueError(f"{sample['id']}: source SHA-256 mismatch")
        polygon = validate_polygon(sample.get("polygon", []))
        config = {**settings, "polygon": [list(point) for point in polygon]}
        config["lost_grace_seconds"] = max(settings.get("lost_grace_seconds", 1.0), 1.5 / settings["sample_fps"])
        DwellEngine(config["polygon"], config["dwell_seconds"], config["motion_threshold"], config["lost_grace_seconds"])
        selected.append((sample, source, config))
    return raw_plan, selected


def identity_assessment(raw_count):
    return {
        "status": "insufficient_qualified_raw_episodes" if raw_count < 2 else "awaiting_manual_target_mapping",
        "identity_pass": None,
        "note": "A pass requires two distinct qualified raw episodes matched to the two annotated target stops, plus separate final groups. Counts alone cannot pass.",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--phase", required=True)
    parser.add_argument("--samples", nargs="+")
    args = parser.parse_args(argv)
    if not SAFE_NAME.fullmatch(args.phase):
        parser.error("--phase must be a simple unique name")
    sys.path.insert(0, str(ROOT))
    plan_path = args.plan.resolve()
    raw_plan, selected = load_plan(plan_path, args.samples)
    phase = ROOT / "data" / "outputs" / STUDY / args.phase
    study = ROOT / "validation" / STUDY
    summary_path = study / f"{args.phase}-attempts.json"
    if phase.exists() or summary_path.exists():
        raise ValueError("Refusing to overwrite a phase; choose a new unique --phase")
    fingerprint = code_fingerprint()
    plan_hash = hashlib.sha256(raw_plan).hexdigest()
    phase.mkdir(parents=True, exist_ok=False)
    study.mkdir(parents=True, exist_ok=True)
    (phase / "plan.json").write_bytes(raw_plan)
    manifest = {"phase": args.phase, "started_at": utc_now(), "plan_path": str(plan_path),
                "plan_sha256": plan_hash, "code_fingerprint": fingerprint,
                "selected_samples": [sample["id"] for sample, _, _ in selected],
                "execution": "serial", "status": "running"}
    save_json(phase / "run.json", manifest)
    attempts = []
    interrupted = False
    for sample, source, config in selected:
        output = phase / sample["id"]
        output.mkdir(exist_ok=False)
        attempt = {"sample_id": sample["id"], "phase": args.phase, "source_file": sample["file"],
                   "source_sha256": sample["sha256"], "plan_sha256": plan_hash, "config": config,
                   "code_fingerprint": fingerprint, "started_at": utc_now(), "status": "running"}
        save_json(output / "attempt.json", attempt)
        start = time.perf_counter()
        last = [-1]

        def progress(update):
            bucket = int(update.get("progress", 0) * 10)
            if bucket != last[0]:
                print(f"{sample['id']}: {update.get('progress', 0):.0%} {update.get('message', '')}", flush=True)
                last[0] = bucket

        try:
            if code_fingerprint() != fingerprint or sha256(source) != sample["sha256"]:
                raise ValueError("Code or input changed after the frozen preflight")
            from ylg.pipeline import run_video

            report = run_video(source, output, config, progress)
            if code_fingerprint() != fingerprint or report["source_sha256"] != sample["sha256"]:
                raise ValueError("Code or input changed during inference; result is invalid")
            raw_count = len(report["raw_events"])
            attempt.update(status="completed", raw_event_count=raw_count, event_count=len(report["events"]),
                           processed_frames=report["processed_frames"], duration_seconds=report["duration_seconds"],
                           model=report["model"], warnings=report.get("warnings", []), quality=report.get("quality"),
                           identity_assessment=identity_assessment(raw_count))
        except (Exception, KeyboardInterrupt) as exc:
            interrupted = isinstance(exc, KeyboardInterrupt)
            attempt.update(status="interrupted" if interrupted else "failed", error_type=type(exc).__name__, error=str(exc),
                           identity_assessment={"status": "not_evaluated_run_failed", "identity_pass": None})
            (output / "failure.txt").write_text(traceback.format_exc())
        attempt.update(finished_at=utc_now(), wall_seconds=round(time.perf_counter() - start, 2))
        save_json(output / "attempt.json", attempt)
        attempts.append(attempt)
        save_json(phase / "attempts.json", attempts)
        save_json(summary_path, attempts)
        print(json.dumps({key: attempt.get(key) for key in ("sample_id", "status", "raw_event_count", "event_count", "wall_seconds", "error")}), flush=True)
        if interrupted or code_fingerprint() != fingerprint:
            break
    manifest.update(finished_at=utc_now(), status="completed" if len(attempts) == len(selected) and all(a["status"] == "completed" for a in attempts) else "incomplete_or_failed",
                    attempted_samples=len(attempts), failed_samples=sum(a["status"] != "completed" for a in attempts))
    save_json(phase / "run.json", manifest)
    return 130 if interrupted else (0 if manifest["status"] == "completed" else 1)


if __name__ == "__main__":
    raise SystemExit(main())
