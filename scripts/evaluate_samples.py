"""Run the declared robustness set; preserve failures and exact code fingerprints."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", required=True)
    parser.add_argument("--code-dir", type=Path, default=ROOT)
    parser.add_argument("--samples", nargs="*")
    args = parser.parse_args()
    sys.path.insert(0, str(args.code_dir.resolve()))
    from ylg.pipeline import run_video

    study = ROOT / "validation" / "robustness-20261127"
    plan = json.loads((study / "plan.json").read_text())
    fingerprint = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in (args.code_dir / "ylg").glob("*.py")}
    phase = ROOT / "data" / "outputs" / "robustness-20261127" / args.phase
    phase.mkdir(parents=True, exist_ok=True)
    attempts = []
    for sample in plan["samples"]:
        if args.samples and sample["id"] not in args.samples:
            continue
        output = phase / sample["id"]
        output.mkdir(exist_ok=True)
        attempt_path = output / "attempt.json"
        if attempt_path.exists():
            raise SystemExit(f"Refusing to overwrite {attempt_path}; use a new phase name.")
        source = ROOT / "data" / "samples" / sample["file"]
        config = {**plan["settings"], "polygon": sample["polygon"]}
        attempt = {"sample_id": sample["id"], "phase": args.phase, "source_filename": source.name,
                   "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                   "config": config, "code_fingerprint": fingerprint, "status": "running"}
        attempt_path.write_text(json.dumps(attempt, ensure_ascii=False, indent=2))
        start = time.perf_counter()
        last = [-1]

        def progress(update):
            bucket = int(update.get("progress", 0) * 10)
            if bucket != last[0]:
                print(f"{sample['id']}: {update.get('progress',0):.0%} {update.get('message','')}", flush=True)
                last[0] = bucket

        try:
            report = run_video(source, output, config, progress)
            attempt.update(status="completed", event_count=len(report["events"]),
                           processed_frames=report["processed_frames"], duration_seconds=report["duration_seconds"],
                           model=report["model"], warnings=report.get("warnings", []), quality=report.get("quality"))
        except Exception as exc:
            attempt.update(status="failed", error_type=type(exc).__name__, error=str(exc))
            (output / "failure.txt").write_text(traceback.format_exc())
        attempt["wall_seconds"] = round(time.perf_counter() - start, 2)
        attempt_path.write_text(json.dumps(attempt, ensure_ascii=False, indent=2) + "\n")
        attempts.append(attempt)
        (study / f"{args.phase}-attempts.json").write_text(json.dumps(attempts, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps({k: attempt[k] for k in ("sample_id", "status", "wall_seconds")}
                         | {"events": attempt.get("event_count"), "error": attempt.get("error")}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
