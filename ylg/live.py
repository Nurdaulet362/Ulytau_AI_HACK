"""Live camera monitoring: RTSP/HLS/webcam -> CFR segments -> existing pipeline.

The stream is captured continuously by FFmpeg into fixed-length constant-frame-
rate MP4 segments. Each finished segment is analysed by the same, tested video
pipeline as an uploaded file, so the stop logic, quality checks and evidence
clips are identical. Everything stays on the local machine.

Known limitation: a stop that crosses a segment boundary is reported per
segment (it can be split into two cards). Choose a segment length well above
the dwell threshold.
"""
from __future__ import annotations

import collections
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit, urlunsplit

ALLOWED_SCHEMES = ("rtsp", "rtsps", "http", "https")
YOUTUBE_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be")


def mask_source(source: str) -> str:
    """Hide camera passwords before anything is logged, saved or returned."""
    try:
        parts = urlsplit(source)
    except ValueError:
        return "<invalid source>"
    if parts.password is None and parts.username is None:
        return source
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    user = parts.username or ""
    return urlunsplit((parts.scheme, f"{user}:***@{host}", parts.path, parts.query, parts.fragment))


def classify_source(source: str) -> str:
    """Return 'url', 'webcam' or 'file'; raise ValueError for anything else."""
    if source == "webcam":
        return "webcam"
    if source.startswith("file:"):
        return "file"
    scheme = urlsplit(source).scheme.lower()
    if scheme not in ALLOWED_SCHEMES or not urlsplit(source).hostname:
        raise ValueError("Укажите адрес камеры rtsp://, rtsps://, http(s)://…m3u8 или webcam")
    return "url"


def resolve_stream(source: str) -> str:
    """Resolve YouTube Live URLs to direct HLS when yt-dlp is available locally."""
    host = (urlsplit(source).hostname or "").lower()
    if host not in YOUTUBE_HOSTS:
        return source
    extra = os.environ.get("YLG_YTDLP_PATH") or str(Path.home() / ".gemini/antigravity/scratch/live_deps")
    if Path(extra).is_dir() and extra not in sys.path:
        sys.path.insert(0, extra)
    try:
        import yt_dlp
    except ImportError as exc:
        raise RuntimeError(
            "Для прямых ссылок YouTube установите yt-dlp или подключите городскую камеру по RTSP / HLS (.m3u8)."
        ) from exc
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "format": "bv*[height<=720]/b[height<=720]/bv*/b",
        "extractor_args": {"youtube": {"player_client": ["ios", "android", "web"]}},
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(source, download=False) or {}
    formats = [f for f in (info.get("formats") or []) if f.get("url") and f.get("vcodec") != "none"]
    if formats:
        hls = [f for f in formats if "m3u8" in (f.get("protocol") or "")]
        pool = hls or formats
        under_720 = [f for f in pool if (f.get("height") or 0) <= 720]
        return sorted(under_720 or pool, key=lambda f: f.get("height") or 0)[-1]["url"]
    url = info.get("url") or info.get("manifest_url")
    if not url:
        raise RuntimeError("Не удалось извлечь видеопоток из ссылки")
    return url


def input_args(source: str, fps: int) -> list[str]:
    kind = classify_source(source)
    if kind == "webcam":
        return ["-f", "avfoundation", "-framerate", "30", "-i", "0"]
    if kind == "file":
        # Simulation of a camera from a local recording, played in real time.
        return ["-re", "-stream_loop", "-1", "-i", source[len("file:"):]]
    resolved = resolve_stream(source)
    if resolved.lower().startswith(("rtsp://", "rtsps://")):
        return ["-rtsp_transport", "tcp", "-timeout", "10000000", "-i", resolved]
    return ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5", "-i", resolved]


def encode_args(fps: int) -> list[str]:
    return ["-an", "-vf", "scale='min(1280,iw)':-2", "-r", str(fps), "-fps_mode", "cfr",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p"]


def segment_command(ffmpeg: str, source: str, pattern: Path, segment_seconds: int, fps: int) -> list[str]:
    return [ffmpeg, "-hide_banner", "-loglevel", "warning", "-nostdin", *input_args(source, fps),
            *encode_args(fps), "-force_key_frames", f"expr:gte(t,n_forced*{segment_seconds})",
            "-f", "segment", "-segment_time", str(segment_seconds), "-reset_timestamps", "1",
            "-segment_format", "mp4", "-segment_format_options", "movflags=+faststart", str(pattern)]


def snapshot_command(ffmpeg: str, source: str, target: Path, seconds: int, fps: int) -> list[str]:
    return [ffmpeg, "-hide_banner", "-loglevel", "warning", "-nostdin", "-y", *input_args(source, fps),
            "-t", str(seconds), *encode_args(fps), "-movflags", "+faststart", str(target)]


def ready_segments(directory: Path, capture_running: bool) -> list[Path]:
    """A segment is complete once a newer one exists or capture has ended."""
    files = sorted(directory.glob("seg_*.mp4"))
    return files if not capture_running else files[:-1]


class LiveSession:
    def __init__(self, *, source: str, config: dict, directory: Path, ffmpeg: str,
                 register: Callable[[Path, str], dict], submit: Callable[[dict, dict], str],
                 job_status: Callable[[str], dict], segment_seconds: int = 30,
                 fps: int = 25, max_backlog: int = 2, label: str | None = None):
        classify_source(source)
        self.id = uuid.uuid4().hex
        self._source = source
        self.public_source = label or mask_source(source)
        self.config = config
        self.directory = directory / self.id
        self.directory.mkdir(parents=True, exist_ok=True)
        self.ffmpeg = ffmpeg
        self.register, self.submit, self.job_status = register, submit, job_status
        self.segment_seconds, self.fps, self.max_backlog = segment_seconds, fps, max_backlog
        self.status = "starting"
        self.message = "Подключение к камере…"
        self.created_at = time.time()
        self.segments: list[dict] = []
        self.dropped = 0
        self.restarts = 0
        self.log = collections.deque(maxlen=12)
        self.stop_event = threading.Event()
        self.process: subprocess.Popen | None = None
        self.lock = threading.RLock()
        self.thread = threading.Thread(target=self._run, name=f"ylg-live-{self.id[:6]}", daemon=True)

    # -- public -----------------------------------------------------------
    def start(self) -> "LiveSession":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.stop_event.set()
        self._terminate()
        with self.lock:
            if self.status not in ("failed",):
                self.status, self.message = "stopped", "Наблюдение остановлено"

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "session_id": self.id, "source": self.public_source, "status": self.status,
                "message": self.message, "created_at": self.created_at, "config": self.config,
                "segment_seconds": self.segment_seconds, "dropped_segments": self.dropped,
                "restarts": self.restarts, "segments": [dict(s) for s in self.segments],
                "events_total": sum(len(s.get("events", [])) for s in self.segments),
                "log": list(self.log),
            }

    # -- internals ----------------------------------------------------------
    def _terminate(self) -> None:
        process = self.process
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()

    def _read_stderr(self, process: subprocess.Popen) -> None:
        for raw in iter(process.stderr.readline, b""):
            line = raw.decode("utf-8", errors="replace").strip()
            if line:
                self.log.append(line.replace(self._source, self.public_source))

    def _launch(self) -> None:
        pattern = self.directory / f"seg_{self.restarts:03d}_%05d.mp4"
        command = segment_command(self.ffmpeg, self._source, pattern, self.segment_seconds, self.fps)
        self.process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        threading.Thread(target=self._read_stderr, args=(self.process,), daemon=True).start()

    def _run(self) -> None:
        processed: set[str] = set()
        try:
            self._launch()
            with self.lock:
                self.status, self.message = "running", "Идёт запись первого фрагмента…"
            while not self.stop_event.is_set():
                running = self.process.poll() is None
                pending = [p for p in ready_segments(self.directory, running) if p.name not in processed]
                if len(pending) > self.max_backlog:
                    # CPU cannot keep up: skip the oldest segments, never hide it.
                    for old in pending[:-self.max_backlog]:
                        processed.add(old.name)
                        old.unlink(missing_ok=True)
                        with self.lock:
                            self.dropped += 1
                    pending = pending[-self.max_backlog:]
                if pending:
                    segment = pending[0]
                    processed.add(segment.name)
                    self._analyse(segment)
                    continue
                if not running:
                    if self.stop_event.is_set():
                        break
                    with self.lock:
                        self.restarts += 1
                        self.status = "reconnecting"
                        self.message = "Поток прервался. Переподключение через 5 с…"
                    if self.stop_event.wait(5):
                        break
                    self._launch()
                    with self.lock:
                        self.status, self.message = "running", "Поток восстановлен"
                    continue
                self.stop_event.wait(0.5)
        except Exception as exc:  # pragma: no cover - surfaced to the operator
            with self.lock:
                self.status, self.message = "failed", f"{type(exc).__name__}: {exc}"
        finally:
            self._terminate()

    def _analyse(self, segment: Path) -> None:
        captured_at = segment.stat().st_mtime - self.segment_seconds
        record = {"name": segment.name, "captured_at": round(captured_at, 3), "status": "queued",
                  "job_id": None, "events": []}
        with self.lock:
            self.segments.append(record)
            self.message = f"Анализ фрагмента {len(self.segments)}"
        try:
            meta = self.register(segment, f"live {time.strftime('%H:%M:%S', time.localtime(captured_at))}")
            job_id = None
            while job_id is None and not self.stop_event.is_set():
                try:
                    job_id = self.submit(meta, self.config)
                except RuntimeError:
                    self.stop_event.wait(1)  # queue busy with another analysis
            if job_id is None:
                record["status"] = "skipped"
                return
            record.update(job_id=job_id, video_id=meta["video_id"], status="running")
            while True:
                job = self.job_status(job_id)
                if job["status"] in ("completed", "failed", "cancelled"):
                    break
                time.sleep(1)
            events = (job.get("result") or {}).get("events", [])
            with self.lock:
                record.update(status=job["status"], error=job.get("error"), events=[{
                    "id": e.get("id"), "thumbnail_url": e.get("thumbnail_url"), "clip_url": e.get("clip_url"),
                    "start_seconds": e.get("start_seconds"),
                    "observed_stationary_seconds": e.get("observed_stationary_seconds"),
                } for e in events])
                self.message = f"Обработано фрагментов: {len(self.segments)}"
        except Exception as exc:
            with self.lock:
                record.update(status="failed", error=f"{type(exc).__name__}: {exc}")


def grab_preview(ffmpeg: str, source: str, target: Path, seconds: int = 3, fps: int = 25,
                 timeout: float = 40) -> None:
    """Record a short CFR clip used to draw the zone on a real camera frame."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = subprocess.run(snapshot_command(ffmpeg, source, target, seconds, fps),
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Камера не ответила вовремя. Проверьте адрес и сеть.") from exc
    if result.returncode or not target.is_file() or target.stat().st_size == 0:
        detail = result.stderr.decode("utf-8", errors="replace").replace(source, mask_source(source))[-400:]
        raise RuntimeError(f"Не удалось получить кадр с камеры. {detail}".strip())


def remove_session_files(directory: Path) -> None:
    shutil.rmtree(directory, ignore_errors=True)
