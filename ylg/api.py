"""Local operator application. Models are loaded only by a processing job."""
from __future__ import annotations

import json
import math
import os
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

import cv2
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("YLG_DATA_DIR", ROOT / "data"))
UPLOADS, OUTPUTS, SAMPLES = DATA / "uploads", DATA / "outputs", ROOT / "data" / "samples"
for directory in (UPLOADS, OUTPUTS):
    directory.mkdir(parents=True, exist_ok=True)

MAX_UPLOAD = 250 * 1024 * 1024
LOCK = threading.RLock()
EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ylg-video")
JOBS: dict[str, dict] = {}
CANCEL: dict[str, threading.Event] = {}
app = FastAPI(title="Yellow Line Guard", version="0.1.0")


def save_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def safe_id(value: str) -> str:
    if len(value) != 32 or any(c not in "0123456789abcdef" for c in value):
        raise HTTPException(404, "Запись не найдена")
    return value


def samples() -> list[dict]:
    manifest = SAMPLES / "sources.json"
    if not manifest.exists():
        return []
    value = json.loads(manifest.read_text(encoding="utf-8"))
    records = value if isinstance(value, list) else value.get("samples", [])
    result = []
    for record in records:
        filename = record.get("filename", record.get("file", record.get("path", "")))
        path = (SAMPLES / filename).resolve()
        if path.is_relative_to(SAMPLES.resolve()) and path.is_file():
            result.append({**record, "filename": filename})
    return result


class SampleRequest(BaseModel):
    sample_id: str


class JobRequest(BaseModel):
    video_id: str
    polygon: list[tuple[float, float]] = Field(min_length=3, max_length=24)
    dwell_seconds: float = Field(default=5, ge=1, le=300)
    sample_fps: float = Field(default=5, ge=1, le=10)
    motion_threshold: float = Field(default=0.025, ge=0.005, le=0.2)
    detector_confidence: float = Field(default=0.4, ge=0.1, le=0.95)
    device: Literal["cpu", "mps"] = "cpu"

    @field_validator("polygon")
    @classmethod
    def validate_polygon(cls, points):
        if any(not math.isfinite(v) or not 0 <= v <= 1 for p in points for v in p):
            raise ValueError("Координаты зоны должны быть между 0 и 1")
        if len(set(points)) != len(points):
            raise ValueError("Уберите повторяющиеся вершины зоны")
        area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1]))) / 2
        if area < 0.0001:
            raise ValueError("Зона слишком мала или имеет нулевую площадь")

        def cross(a, b, c):
            return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

        def intersects(a, b, c, d):
            x, y, z, w = cross(a, b, c), cross(a, b, d), cross(c, d, a), cross(c, d, b)
            if x * y < 0 and z * w < 0:
                return True
            for sign, p, q, r in ((x, a, b, c), (y, a, b, d), (z, c, d, a), (w, c, d, b)):
                if abs(sign) < 1e-12 and min(p[0], q[0]) <= r[0] <= max(p[0], q[0]) and min(p[1], q[1]) <= r[1] <= max(p[1], q[1]):
                    return True
            return False

        count = len(points)
        for i in range(count):
            for j in range(i + 1, count):
                if j == i + 1 or (i == 0 and j == count - 1):
                    continue
                if intersects(points[i], points[(i + 1) % count], points[j], points[(j + 1) % count]):
                    raise ValueError("Границы зоны не должны пересекаться")
        return points


class ReviewRequest(BaseModel):
    status: Literal["pending", "confirmed", "rejected"]


def register_video(path: Path, name: str, source: dict | None = None, video_id: str | None = None) -> dict:
    import hashlib

    video_id = video_id or uuid.uuid4().hex
    directory = UPLOADS / video_id
    directory.mkdir(parents=True, exist_ok=True)
    capture = cv2.VideoCapture(str(path))
    try:
        success, frame = capture.read()
        fps = float(capture.get(cv2.CAP_PROP_FPS))
        frames = float(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        if not success or fps <= 0 or not math.isfinite(fps) or frames <= 0:
            raise HTTPException(422, "Не удалось прочитать видео. Используйте MP4, MOV, AVI или WebM.")
        duration = frames / fps
        if not math.isfinite(duration) or duration > 600:
            raise HTTPException(422, "Для локального MVP выберите видео длительностью до 10 минут.")
        height, width = frame.shape[:2]
        first_frame = frame
        first_timestamp = float(capture.get(cv2.CAP_PROP_POS_MSEC)) / 1000
        preview_seconds = round(first_timestamp, 3) if math.isfinite(first_timestamp) and first_timestamp >= 0 else None
        preview_frame_index = 0
        preview_warning = None

        def visible(candidate):
            # This is only a basic preview visibility check, not a claim that
            # the camera, zone, weather or detector is suitable for analysis.
            scale = min(1, 320 / candidate.shape[1])
            small = cv2.resize(candidate, (max(1, round(candidate.shape[1] * scale)),
                                            max(1, round(candidate.shape[0] * scale))))
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            mean, deviation = cv2.meanStdDev(gray)
            return float(mean[0, 0]) >= 8 and float(deviation[0, 0]) >= 10 and float((gray >= 32).mean()) >= 0.05

        if not visible(first_frame):
            selected = False
            next_sample_seconds = 0.2
            # Decode sequentially instead of seeking: both the thumbnail and
            # its timestamp refer to the actual decoded source frame. At most
            # three seconds are scanned, with visibility sampled at about 5 fps.
            last_frame_index = min(int(frames) - 1, math.floor(3 * fps))
            for index in range(1, last_frame_index + 1):
                success, candidate = capture.read()
                if not success:
                    break
                candidate_seconds = float(capture.get(cv2.CAP_PROP_POS_MSEC)) / 1000
                if math.isfinite(candidate_seconds) and candidate_seconds > 3:
                    break
                elapsed = index / fps
                if elapsed + 1e-7 < next_sample_seconds:
                    continue
                next_sample_seconds = (math.floor(elapsed * 5 + 1e-7) + 1) / 5
                # Never invent a later thumbnail time from FPS when PTS is
                # absent or repeated. The analysis validates timing separately.
                if (math.isfinite(candidate_seconds) and candidate_seconds > 0
                        and (preview_seconds is None or candidate_seconds > preview_seconds)
                        and visible(candidate)):
                    frame = candidate
                    preview_seconds = round(candidate_seconds, 3)
                    preview_frame_index = index
                    selected = True
                    break
            if not selected:
                frame = first_frame
                preview_warning = (
                    "Среди кадров первых 3 секунд не найден достаточно видимый контрастный кадр для разметки. "
                    "Показан первый кадр; проверьте сцену или выберите другое видео."
                )
        if preview_seconds is None:
            preview_warning = (preview_warning + " " if preview_warning else "") + "Временная метка кадра предпросмотра недоступна."
        if not cv2.imwrite(str(directory / "preview.jpg"), frame):
            raise HTTPException(500, "Не удалось сохранить кадр предпросмотра")
    finally:
        capture.release()
    with path.open("rb") as stream:
        source_sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
    meta = {
        "video_id": video_id, "name": name, "width": width, "height": height,
        "duration_seconds": round(duration, 3), "fps": fps,
        "preview_url": f"/uploads/{video_id}/preview.jpg",
        "preview_seconds": preview_seconds, "preview_frame_index": preview_frame_index,
        "preview_warning": preview_warning, "source_sha256": source_sha256,
        "video_url": f"/api/videos/{video_id}/content", "path": str(path.resolve()), "source": source,
    }
    save_json(directory / "metadata.json", meta)
    return {k: v for k, v in meta.items() if k != "path"}


def video_metadata(video_id: str) -> dict:
    file = UPLOADS / safe_id(video_id) / "metadata.json"
    if not file.is_file():
        raise HTTPException(404, "Видео не найдено. Выберите его заново.")
    return read_json(file)


def persist(job: dict) -> None:
    save_json(OUTPUTS / job["job_id"] / "job.json", job)


def get_job(job_id: str) -> dict:
    safe_id(job_id)
    with LOCK:
        if job_id not in JOBS:
            file = OUTPUTS / job_id / "job.json"
            if not file.exists():
                raise HTTPException(404, "Обработка не найдена")
            job = read_json(file)
            if job["status"] in ("queued", "running"):
                job.update(status="failed", error="Приложение было перезапущено. Запустите обработку заново.")
                persist(job)
            JOBS[job_id] = job
        return JOBS[job_id]


def add_output_urls(result: dict, job_id: str) -> dict:
    base = f"/outputs/{job_id}/"
    for event in result.get("events", []):
        for field in ("thumbnail", "clip"):
            path = event.get(f"{field}_path")
            if path:
                event[f"{field}_url"] = base + path
    annotated = result.get("annotated_video_path", result.get("annotated_path", "annotated.mp4"))
    if (OUTPUTS / job_id / annotated).exists():
        result["annotated_video_url"] = base + annotated
    return result


def process_job(job_id: str, metadata: dict, config: dict) -> None:
    job = JOBS[job_id]
    cancelled = CANCEL[job_id]
    output = OUTPUTS / job_id
    try:
        if cancelled.is_set():
            with LOCK:
                job.update(status="cancelled", message="Обработка отменена")
                persist(job)
            return
        with LOCK:
            job.update(status="running", message="Подготовка модели. При первом запуске загружаются открытые веса.")
            persist(job)

        from ylg.pipeline import run_video

        last_save = 0.0

        def progress(update):
            nonlocal last_save
            with LOCK:
                job.update(update if isinstance(update, dict) else {"progress": float(update)})
                job["progress"] = max(0, min(1, job.get("progress", 0)))
                if time.monotonic() - last_save > 2:
                    persist(job)
                    last_save = time.monotonic()

        result = run_video(Path(metadata["path"]), output, config, progress, cancelled)
        with LOCK:
            if cancelled.is_set():
                job.update(status="cancelled", message="Обработка отменена")
            else:
                result = add_output_urls(result, job_id)
                result["source"] = metadata.get("source")
                job.update(status="completed", progress=1, message="Обработка завершена", result=result)
                save_json(output / "result.json", result)
            persist(job)
    except Exception as exc:
        import logging
        logging.exception("Video job %s failed", job_id)
        with LOCK:
            job.update(status="cancelled" if cancelled.is_set() else "failed",
                       message="Обработка отменена" if cancelled.is_set() else "Обработка остановлена",
                       error=f"{type(exc).__name__}: {exc}")
            persist(job)


@app.get("/api/health")
def health():
    return {"status": "ok", "version": app.version, "mode": "local"}


@app.get("/api/samples")
def list_samples():
    return {"samples": samples()}


@app.post("/api/videos/sample")
def select_sample(request: SampleRequest):
    selected = next((s for s in samples() if s["id"] == request.sample_id), None)
    if selected is None:
        raise HTTPException(404, "Учебный пример не найден. Запустите scripts/download_samples.py.")
    return register_video(SAMPLES / selected["filename"], selected.get("name", selected["filename"]), selected)


@app.post("/api/videos")
async def upload_video(file: UploadFile = File(...)):
    suffix = Path(file.filename or "video.mp4").suffix.lower()
    if suffix not in (".mp4", ".mov", ".webm", ".avi", ".mkv", ".m4v"):
        raise HTTPException(422, "Поддерживаются MP4, MOV, WebM, AVI и MKV")
    video_id = uuid.uuid4().hex
    directory = UPLOADS / video_id
    directory.mkdir()
    path = directory / ("input" + suffix)
    size = 0
    try:
        with path.open("wb") as target:
            while block := await file.read(1024 * 1024):
                size += len(block)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, "Максимальный размер видео — 250 МБ")
                target.write(block)
        return register_video(path, Path(file.filename or "Видео").name, video_id=video_id)
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    finally:
        await file.close()


@app.get("/api/videos/{video_id}/content")
def video_content(video_id: str):
    meta = video_metadata(video_id)
    if not Path(meta["path"]).is_file():
        raise HTTPException(404, "Исходное видео отсутствует")
    return FileResponse(meta["path"])


class QueueBusy(RuntimeError):
    pass


def enqueue_job(meta: dict, config: dict) -> str:
    with LOCK:
        if sum(j["status"] in ("queued", "running") for j in JOBS.values()) >= 2:
            raise QueueBusy("Уже выполняется обработка. Дождитесь результата или отмените её.")
        job_id = uuid.uuid4().hex
        (OUTPUTS / job_id).mkdir()
        job = {"job_id": job_id, "video_id": meta["video_id"], "status": "queued", "progress": 0,
               "message": "Ожидание обработки", "config": config, "created_at": time.time()}
        JOBS[job_id] = job
        CANCEL[job_id] = threading.Event()
        persist(job)
        EXECUTOR.submit(process_job, job_id, meta, config)
    return job_id


@app.post("/api/jobs", status_code=202)
def create_job(request: JobRequest):
    meta = video_metadata(request.video_id)
    if request.dwell_seconds > meta["duration_seconds"]:
        raise HTTPException(422, "Порог длительности больше длины видео")
    try:
        job_id = enqueue_job(meta, request.model_dump(exclude={"video_id"}))
    except QueueBusy as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    with LOCK:
        return json.loads(json.dumps(get_job(job_id)))


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    with LOCK:
        job = get_job(job_id)
        if job["status"] in ("queued", "running"):
            CANCEL[job_id].set()
            if job["status"] == "queued":
                job.update(status="cancelled", message="Обработка отменена")
            else:
                job["message"] = "Остановка после текущего кадра…"
            persist(job)
        return {"status": job["status"]}


@app.patch("/api/jobs/{job_id}/events/{event_id}")
def review_event(job_id: str, event_id: str, request: ReviewRequest):
    with LOCK:
        job = get_job(job_id)
        if job["status"] != "completed":
            raise HTTPException(409, "Сначала дождитесь завершения обработки")
        event = next((e for e in job["result"].get("events", []) if str(e["id"]) == event_id), None)
        if event is None:
            raise HTTPException(404, "Событие не найдено")
        event.update(status=request.status, reviewed_at=time.time())
        save_json(OUTPUTS / job_id / "result.json", job["result"])
        persist(job)
        return event


# ---------------------------------------------------------------- live cameras
LIVE_DIR = DATA / "live"
LIVE_SESSIONS: dict = {}


def live_source(value: str) -> str:
    """Map public input to an FFmpeg source; local files only via sample IDs."""
    from ylg.live import classify_source

    value = value.strip()
    if value.startswith("sample:"):
        selected = next((s for s in samples() if s["id"] == value[len("sample:"):]), None)
        if selected is None:
            raise HTTPException(404, "Учебный пример не найден")
        return "file:" + str((SAMPLES / selected["filename"]).resolve())
    if value.startswith("file:"):
        raise HTTPException(422, "Локальные файлы загружайте через обычный анализ")
    try:
        classify_source(value)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return value


def live_ffmpeg() -> str:
    from ylg.pipeline import ffmpeg_executable

    executable = ffmpeg_executable()
    if not executable:
        raise HTTPException(500, "FFmpeg не найден. Выполните ./scripts/setup.sh")
    return executable


class LivePreviewRequest(BaseModel):
    source: str = Field(min_length=3, max_length=2000)


class LiveStartRequest(JobRequest):
    video_id: str = ""
    source: str = Field(min_length=3, max_length=2000)
    segment_seconds: int = Field(default=30, ge=10, le=300)



@app.post("/api/live/preview")
def live_preview(request: LivePreviewRequest):
    from ylg.live import grab_preview

    source = live_source(request.source)
    target = LIVE_DIR / "previews" / f"{uuid.uuid4().hex}.mp4"
    try:
        grab_preview(live_ffmpeg(), source, target)
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc
    return register_video(target, "Кадр камеры")


@app.post("/api/live/sessions", status_code=201)
def live_start(request: LiveStartRequest):
    from ylg.live import LiveSession

    if request.dwell_seconds >= request.segment_seconds:
        raise HTTPException(422, "Порог остановки должен быть меньше длины фрагмента")
    with LOCK:
        active = [s for s in LIVE_SESSIONS.values() if s.status in ("starting", "running", "reconnecting")]
        if len(active) >= 2:
            raise HTTPException(409, "На одном ноутбуке поддерживается до двух камер одновременно")
    config = request.model_dump(exclude={"video_id", "source", "segment_seconds"})

    def register(path: Path, name: str) -> dict:
        return register_video(path, name)

    def submit(meta: dict, cfg: dict) -> str:
        return enqueue_job(video_metadata(meta["video_id"]), cfg)

    def status(job_id: str) -> dict:
        with LOCK:
            return json.loads(json.dumps(get_job(job_id)))

    raw = request.source.strip()
    label = f"Симуляция камеры: {raw[len('sample:'):]}" if raw.startswith("sample:") else None
    session = LiveSession(source=live_source(raw), config=config, directory=LIVE_DIR,
                          ffmpeg=live_ffmpeg(), register=register, submit=submit, job_status=status,
                          segment_seconds=request.segment_seconds, label=label)
    with LOCK:
        LIVE_SESSIONS[session.id] = session
    session.start()
    return session.snapshot()


@app.get("/api/live/sessions")
def live_list():
    return {"sessions": [s.snapshot() for s in LIVE_SESSIONS.values()]}


def live_session(session_id: str):
    session = LIVE_SESSIONS.get(safe_id(session_id))
    if session is None:
        raise HTTPException(404, "Наблюдение не найдено")
    return session


@app.get("/api/live/sessions/{session_id}")
def live_status(session_id: str):
    return live_session(session_id).snapshot()


@app.post("/api/live/sessions/{session_id}/stop")
def live_stop(session_id: str):
    session = live_session(session_id)
    session.stop()
    return session.snapshot()


def _stop_live_sessions():
    for session in list(LIVE_SESSIONS.values()):
        session.stop()


import atexit  # noqa: E402

atexit.register(_stop_live_sessions)


@app.get("/live")
def live_page():
    return FileResponse(ROOT / "static" / "live.html")


app.mount("/outputs", StaticFiles(directory=OUTPUTS), name="outputs")
app.mount("/uploads", StaticFiles(directory=UPLOADS), name="uploads")
app.mount("/static", StaticFiles(directory=ROOT / "static", check_dir=False), name="static")


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")
