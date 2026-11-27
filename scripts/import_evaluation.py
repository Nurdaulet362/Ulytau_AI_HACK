"""Open genuine completed batch evaluations in the operator UI without inference.

Reports and media are preserved byte-for-byte; mutable review decisions live in
separate result/job files. This is a saved-result import, never a new ML run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", default="after")
    args = parser.parse_args()
    from ylg.api import OUTPUTS, SAMPLES, add_output_urls, register_video, samples, save_json

    directory = OUTPUTS / "robustness-20261127" / args.phase
    sources = {source["id"]: source for source in samples()}
    mapping = {}
    for sample in sorted(directory.iterdir()):
        report_path = sample / "report.json"
        if not report_path.is_file():
            continue
        report_bytes = report_path.read_bytes()
        report_hash = hashlib.sha256(report_bytes).hexdigest()
        job_id = report_hash[:32]
        output = OUTPUTS / job_id
        source = sources[sample.name]
        source_path = SAMPLES / source["filename"]
        report = json.loads(report_bytes)
        with source_path.open("rb") as stream:
            assert hashlib.file_digest(stream, "sha256").hexdigest() == report["source_sha256"]
        attempt = json.loads((sample / "attempt.json").read_text())
        assert attempt["status"] == "completed"
        if not output.exists():
            metadata = register_video(source_path, source["name"], source)
            shutil.copytree(sample, output, copy_function=os.link)
            result = add_output_urls(report, job_id)
            result["source"] = source
            result["saved_evaluation_import"] = {
                "original_report_sha256": report_hash, "original_directory": str(sample.relative_to(ROOT)),
                "phase": args.phase, "is_new_inference": False,
            }
            job = {"job_id": job_id, "video_id": metadata["video_id"], "status": "completed", "progress": 1,
                   "message": "Сохранённый результат проверочного прогона", "config": result["config"],
                   "created_at": (sample / "attempt.json").stat().st_mtime - attempt["wall_seconds"],
                   "imported_at": time.time(), "result": result}
            save_json(output / "result.json", result)
            save_json(output / "job.json", job)
        mapping[sample.name] = {"job_id": job_id, "url": f"/?job={job_id}",
                                "report_sha256": report_hash, "is_new_inference": False}
    path = OUTPUTS / "robustness-20261127" / f"{args.phase}-ui-jobs.json"
    save_json(path, mapping)
    print(json.dumps(mapping, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
