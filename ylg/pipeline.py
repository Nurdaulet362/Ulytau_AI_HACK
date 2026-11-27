"""Local-video → RF-DETR → ByteTrack → review events and evidence artifacts."""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from .detector import VehicleDetector
from .engine import DwellEngine, Observation
from .quality import CameraQuality
from .association import associate_events

ANALYSIS_VERSION = "0.3.0"


class ProcessingCancelled(RuntimeError):
    pass


CFR_REQUIRED_MESSAGE = (
    "Видео имеет переменную частоту кадров (VFR) или некорректные временные метки. "
    "Для совпадения времени событий и видео создайте отдельную CFR-копию: "
    ".venv/bin/python scripts/normalize_video.py input.mp4 output_cfr.mp4 "
    "— затем загрузите её заново."
)


def _checked_cfr_timestamp(timestamp: float, frame_index: int, fps: float,
                           previous: float | None = None) -> float:
    """Require the source PTS to match the CFR preview's time axis.

    Allow small container time-base rounding (2 ms or 5% of a frame), but
    never manufacture timestamps for absent, repeated or irregular PTS.
    Comparing against the absolute frame clock also catches cumulative drift.
    """
    tolerance = max(0.002, 0.05 / fps)
    expected = frame_index / fps
    if (not math.isfinite(timestamp) or timestamp < 0
            or (previous is not None and timestamp <= previous)
            or abs(timestamp - expected) > tolerance):
        raise ValueError(CFR_REQUIRED_MESSAGE)
    return timestamp


def _check_cfr_capture(capture, fps: float, declared_frames: int,
                       cancel: threading.Event | None, on_progress: Callable) -> int:
    """Check every decoded timestamp before loading any ML model.

    A streaming decode uses bounded memory and the same timestamp API as the
    actual analysis. The caller must reopen the capture after this pass.
    """
    import cv2

    previous = None
    count = 0
    while True:
        if cancel is not None and cancel.is_set():
            raise ProcessingCancelled("Processing cancelled")
        ok, _ = capture.read()
        if not ok:
            break
        timestamp = float(capture.get(cv2.CAP_PROP_POS_MSEC)) / 1000
        previous = _checked_cfr_timestamp(timestamp, count, fps, previous)
        count += 1
        if count == 1 or count % max(1, round(fps)) == 0:
            fraction = min(1.0, count / declared_frames) if declared_frames > 0 else 0
            on_progress(0.002 + 0.006 * fraction, f"Проверка времени видео: {count} кадров")
    if count == 0:
        raise ValueError("The video contains no decodable frames.")
    return count


def ffmpeg_executable() -> str | None:
    executable = shutil.which("ffmpeg")
    if executable:
        return executable
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        return None


def _ffmpeg(args: list[str], cancel: threading.Event | None):
    process = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    while True:
        try:
            _, stderr = process.communicate(timeout=0.25)
            if process.returncode:
                raise RuntimeError(stderr.decode("utf-8", errors="replace")[-1200:])
            return
        except subprocess.TimeoutExpired:
            if cancel is not None and cancel.is_set():
                process.terminate()
                try:
                    process.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
                raise ProcessingCancelled("Processing cancelled")


def _annotate(frame, tracked, engine, timestamp, quality_record=None):
    import cv2
    import numpy as np

    image = frame.copy()
    height, width = image.shape[:2]
    polygon = np.array([(round(x * width), round(y * height)) for x, y in engine.polygon], dtype=np.int32)
    overlay = image.copy()
    cv2.fillPoly(overlay, [polygon], (35, 155, 240))
    image = cv2.addWeighted(overlay, 0.14, image, 0.86, 0)
    cv2.polylines(image, [polygon], True, (25, 195, 255), 2)
    if tracked is not None and tracked.tracker_id is not None:
        for i, track_id in enumerate(tracked.tracker_id):
            if int(track_id) < 0:
                continue
            track = engine.tracks.get(int(track_id))
            box = [int(v) for v in tracked.xyxy[i]]
            state = track.state if track else "TRACKED"
            elapsed = track.observed_seconds if track else 0.0
            review = track is not None and track.event is not None
            color = (80, 110, 255) if review else (130, 225, 110)
            cv2.rectangle(image, tuple(box[:2]), tuple(box[2:]), color, 2)
            label = f"#{track_id} {state} {elapsed:.1f}s" + (" REVIEW" if review else "")
            cv2.putText(image, label, (max(0, box[0]), max(22, box[1] - 9)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)
    cv2.rectangle(image, (0, 0), (min(width, 710), 40), (24, 28, 31), -1)
    cv2.putText(image, f"VIDEO {timestamp:.2f}s | Yellow Line Guard | HUMAN REVIEW", (12, 27),
                cv2.FONT_HERSHEY_SIMPLEX, 0.56, (240, 242, 245), 1)
    if quality_record is not None and not quality_record["usable"]:
        cv2.rectangle(image, (0, 42), (min(width, 850), 82), (30, 45, 110), -1)
        cv2.putText(image, f"NOT EVALUATED: {quality_record['reason']} | zone must be verified", (12, 69),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.56, (240, 242, 245), 1)
    return image


def _validated_config(config):
    result = {
        "polygon": config.get("polygon", [[0.1, 0.35], [0.9, 0.35], [0.9, 0.95], [0.1, 0.95]]),
        "dwell_seconds": float(config.get("dwell_seconds", 5)),
        "motion_threshold": float(config.get("motion_threshold", 0.025)),
        "sample_fps": float(config.get("sample_fps", 5)),
        "detector_confidence": float(config.get("detector_confidence", 0.4)),
        "lost_grace_seconds": float(config.get("lost_grace_seconds", 1.0)),
        "device": config.get("device", "cpu"),
    }
    if not 0 < result["sample_fps"] <= 30 or not math.isfinite(result["sample_fps"]):
        raise ValueError("sample_fps must be between 0 and 30.")
    if not 0.05 <= result["detector_confidence"] <= 1:
        raise ValueError("detector_confidence must be between 0.05 and 1.")
    # Grace must cover one regular sampling interval; it still does not earn
    # time for explicitly missing observations.
    result["lost_grace_seconds"] = max(result["lost_grace_seconds"], 1.5 / result["sample_fps"])
    return result


def run_video(input_path: Path, output_dir: Path, config: dict,
              on_progress: Callable[[dict], None], cancel: threading.Event | None = None) -> dict:
    """Process a real local video. Importing this module does not load ML weights.

    Only verified CFR input is accepted. Events use source presentation timestamps.
    ``on_progress`` receives a dict
    with progress (0..1), processed_frames, timestamp_seconds and message.
    Outputs use relative paths. Clips preserve source imagery; the annotated
    preview shows sampled detections held until the next sampled frame.
    """
    import cv2

    input_path, output_dir = Path(input_path), Path(output_dir)
    if not input_path.is_file():
        raise FileNotFoundError("The input video does not exist.")
    cfg = _validated_config(config)
    engine = DwellEngine(cfg["polygon"], cfg["dwell_seconds"], cfg["motion_threshold"], cfg["lost_grace_seconds"])
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "thumbnails").mkdir(exist_ok=True)
    (output_dir / "clips").mkdir(exist_ok=True)
    cap = cv2.VideoCapture(str(input_path))
    if not cap.isOpened():
        raise ValueError("Cannot decode this video. Use an MP4 file with a supported codec.")
    writer = None
    started = time.monotonic()
    processed = 0
    frame_index = 0
    last_timestamp = -1.0
    next_sample = 0.0
    tracked = None
    quality_record = None
    warnings = []

    def progress(value, message):
        on_progress({"progress": round(value, 4), "processed_frames": processed,
                     "timestamp_seconds": round(max(0, last_timestamp), 3), "message": message})

    def cancelled():
        if cancel is not None and cancel.is_set():
            raise ProcessingCancelled("Processing cancelled")

    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS))
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if not math.isfinite(fps) or fps <= 0 or width <= 0 or height <= 0:
            raise ValueError("Video has invalid frame-rate or size metadata.")
        progress(0.002, "Проверка постоянной частоты кадров до загрузки модели")
        _check_cfr_capture(cap, fps, frame_count, cancel, progress)
        cap.release()
        cap = cv2.VideoCapture(str(input_path))
        if not cap.isOpened():
            raise ValueError("Не удалось повторно открыть видео после проверки времени.")
        cancelled()

        from trackers import ByteTrackTracker

        expected_duration = frame_count / fps if frame_count > 0 else 0
        actual_sample_fps = min(cfg["sample_fps"], fps)
        quality = CameraQuality(actual_sample_fps)
        tracker = ByteTrackTracker(
            frame_rate=actual_sample_fps,
            lost_track_buffer=max(1, round(cfg["lost_grace_seconds"] * 30)),
            track_activation_threshold=cfg["detector_confidence"],
            high_conf_det_threshold=cfg["detector_confidence"],
            minimum_consecutive_frames=1,
        )
        progress(0.01, "Загрузка локальной модели RF-DETR Nano")
        cancelled()
        detector = VehicleDetector(cfg["device"], cfg["detector_confidence"], config.get("weights_path"))
        detector.load()
        cancelled()
        progress(0.015, "Модель загружена. Начинается анализ видеокадров")
        raw_preview = output_dir / "annotated.raw.mp4"
        preview_scale = min(1, 1280 / width)
        preview_size = (max(2, round(width * preview_scale) // 2 * 2), max(2, round(height * preview_scale) // 2 * 2))
        writer = cv2.VideoWriter(str(raw_preview), cv2.VideoWriter_fourcc(*"mp4v"), fps, preview_size)
        if not writer.isOpened():
            raise RuntimeError("Cannot create the annotated video output.")
        with (output_dir / "observations.jsonl").open("w", encoding="utf-8") as observations_file:
            while True:
                cancelled()
                ok, frame = cap.read()
                if not ok:
                    break
                decoder_timestamp = float(cap.get(cv2.CAP_PROP_POS_MSEC)) / 1000.0
                timestamp = _checked_cfr_timestamp(
                    decoder_timestamp, frame_index, fps, last_timestamp if frame_index else None)
                last_timestamp = timestamp
                if timestamp + 1e-7 >= next_sample:
                    detections = detector.predict(frame)
                    tracked = tracker.update(detections, timestamp=timestamp)
                    observations = []
                    records = []
                    if tracked.tracker_id is not None:
                        for i, track_id in enumerate(tracked.tracker_id):
                            confidence = float(tracked.confidence[i])
                            box = tuple(float(v) for v in tracked.xyxy[i])
                            class_id = int(tracked.class_id[i])
                            records.append({"track_id": int(track_id), "bbox": list(box),
                                            "confidence": confidence, "class_id": class_id})
                            if track_id >= 0 and confidence >= cfg["detector_confidence"]:
                                observations.append(Observation(int(track_id), box, confidence, class_id))
                    # Exclude vehicles from camera-motion estimation. Keep raw
                    # detections in the audit log even on unusable frames.
                    quality_record = quality.check(frame, timestamp, detections.xyxy)
                    new_events = engine.update(timestamp, observations if quality_record["usable"] else [], (width, height))
                    observations_file.write(json.dumps({"frame_index": frame_index, "timestamp_seconds": timestamp,
                                                        "tracks": records, "quality": quality_record}, ensure_ascii=False) + "\n")
                    processed += 1
                    next_sample = (math.floor(timestamp * actual_sample_fps + 1e-7) + 1) / actual_sample_fps
                    annotated = _annotate(frame, tracked, engine, timestamp, quality_record)
                    for event in new_events:
                        thumbnail = f"thumbnails/{event['id']}.jpg"
                        if cv2.imwrite(str(output_dir / thumbnail), annotated):
                            event["thumbnail_path"] = thumbnail
                        else:
                            warnings.append(f"Could not write thumbnail for {event['id']}.")
                    progress(min(0.88, 0.02 + 0.86 * timestamp / expected_duration) if expected_duration else 0.5,
                             f"Обработано кадров: {processed}; событий: {len(engine.events)}")
                else:
                    annotated = _annotate(frame, tracked, engine, timestamp, quality_record)
                writer.write(cv2.resize(annotated, preview_size) if (width, height) != preview_size else annotated)
                frame_index += 1
        if frame_index == 0:
            raise ValueError("The video contains no decodable frames.")
        engine.finish()
        duration = last_timestamp + 1 / fps
        if frame_count > 0 and frame_index < frame_count - 1:
            warnings.append("Decoding ended before the declared frame count; report covers only decoded frames.")
        writer.release()
        writer = None
        cap.release()
        progress(0.89, "Проверка внешности и связывание фрагментов после смены ID")
        rows = [json.loads(line) for line in (output_dir / "observations.jsonl").read_text().splitlines()]
        events, association = associate_events(input_path, engine.events, rows, actual_sample_fps, cancelled, cfg["detector_confidence"])
        (output_dir / "association.json").write_text(json.dumps(association, ensure_ascii=False, indent=2), encoding="utf-8")
        (output_dir / "raw-events.json").write_text(json.dumps(engine.events, ensure_ascii=False, indent=2), encoding="utf-8")
        progress(0.90, "Подготовка видео и фрагментов событий")
        encoder = ffmpeg_executable()
        preview_path = output_dir / "annotated.mp4"
        preview_codec = "mpeg4"
        if encoder:
            try:
                _ffmpeg([encoder, "-hide_banner", "-loglevel", "error", "-y", "-i", str(raw_preview),
                         "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p",
                         "-movflags", "+faststart", str(preview_path)], cancel)
                raw_preview.unlink()
                preview_codec = "h264"
            except RuntimeError as exc:
                if isinstance(exc, ProcessingCancelled):
                    raise
                warnings.append("H.264 encoding failed; the MPEG-4 preview may need an external player.")
                raw_preview.replace(preview_path)
        else:
            raw_preview.replace(preview_path)
            warnings.append("FFmpeg is unavailable: preview uses MPEG-4; event clips were not generated.")
        for index, event in enumerate(events):
            cancelled()
            if encoder:
                clip_start = max(0, event["start_seconds"] - 2)
                clip_end = min(duration, event["end_seconds"] + 2)
                clip_path = f"clips/{event['id']}.mp4"
                try:
                    _ffmpeg([encoder, "-hide_banner", "-loglevel", "error", "-y", "-ss", str(clip_start),
                             "-i", str(input_path), "-t", str(clip_end - clip_start), "-an", "-c:v", "libx264",
                             "-preset", "veryfast", "-crf", "23", "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                             "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output_dir / clip_path)], cancel)
                    event.update(clip_path=clip_path, clip_start_seconds=round(clip_start, 3),
                                 clip_end_seconds=round(clip_end, 3), clip_is_source_footage=True)
                except RuntimeError as exc:
                    if isinstance(exc, ProcessingCancelled):
                        raise
                    warnings.append(f"Could not encode clip for {event['id']}.")
            progress(0.92 + 0.06 * (index + 1) / max(1, len(events)), "Сохранение доказательств")
        source_hash = hashlib.sha256()
        with input_path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                source_hash.update(block)
        report = {
            "schema_version": "1.2", "analysis_version": ANALYSIS_VERSION, "events": events,
            "raw_events": engine.events, "raw_events_path": "raw-events.json", "association_path": "association.json",
            "association": {key: value for key, value in association.items() if key != "candidates"},
            "code_fingerprint": {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                                 for name in ("pipeline.py", "engine.py", "quality.py", "detector.py", "association.py")},
            "quality": quality.summary(duration),
            "duration_seconds": round(duration, 3), "processed_frames": processed,
            "decoded_frames": frame_index, "source_fps": fps, "sample_fps": actual_sample_fps,
            "frame_width": width, "frame_height": height,
            "model": detector.metadata(), "config": cfg,
            "processing_seconds": round(time.monotonic() - started, 2),
            "annotated_path": "annotated.mp4", "preview_path": "annotated.mp4", "preview_codec": preview_codec,
            "observations_path": "observations.jsonl", "source_sha256": source_hash.hexdigest(),
            "closed_observations": engine.closed_observations, "warnings": warnings,
            "timestamp_basis": "validated_constant_frame_rate_presentation_time",
            "limitations": [
                "Events require human review and are not legal determinations.",
                "The zone is configured manually for a fixed camera.",
                "Only constant-frame-rate video with verified presentation timestamps is accepted.",
                "Motion below the configured image-space tolerance is not distinguishable from detector jitter.",
                "No number-plate recognition or cross-camera identification is performed.",
                "Preview holds sampled detections between inference frames; clips show original source footage.",
                "Camera-quality checks are heuristic; excluded intervals are not evidence of absence of stops.",
                "Tracker identity changes may produce repeated events for the same physical vehicle.",
                "Fragment linking uses image appearance and observed continuity, not a verified vehicle identity.",
                "A visually indistinguishable replacement or repeat stop entirely hidden by a short occlusion cannot be ruled out.",
            ],
        }
        (output_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        progress(1.0, "Обработка завершена")
        return report
    finally:
        cap.release()
        if writer is not None:
            writer.release()
