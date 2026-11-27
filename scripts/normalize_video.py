"""Explicitly create a separate CFR copy; never overwrite or silently replace a source."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import subprocess
from pathlib import Path


def normalize_video(source: Path, output: Path, fps: float = 25) -> Path:
    source, output = source.expanduser().resolve(), output.expanduser().resolve()
    if not source.is_file():
        raise ValueError("Исходное видео не найдено.")
    if source == output or output.exists():
        raise ValueError("Укажите новый выходной файл: исходник и существующие файлы не перезаписываются.")
    if output.suffix.lower() != ".mp4":
        raise ValueError("Выходной файл должен иметь расширение .mp4.")
    if not math.isfinite(fps) or not 1 <= fps <= 60:
        raise ValueError("FPS должен быть числом от 1 до 60.")
    executable = shutil.which("ffmpeg")
    if executable is None:
        import imageio_ffmpeg

        executable = imageio_ffmpeg.get_ffmpeg_exe()
    output.parent.mkdir(parents=True, exist_ok=True)
    rate = f"{fps:g}"
    command = [executable, "-hide_banner", "-loglevel", "error", "-n", "-i", str(source),
               "-map", "0:v:0", "-an", "-vf", f"fps=fps={rate}:start_time=0,setpts=N/({rate}*TB),scale=trunc(iw/2)*2:trunc(ih/2)*2",
               "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-pix_fmt", "yuv420p",
               "-r", rate, "-fps_mode", "cfr", "-movflags", "+faststart", str(output)]
    try:
        subprocess.run(command, check=True)
    except (subprocess.CalledProcessError, KeyboardInterrupt):
        output.unlink(missing_ok=True)
        raise

    def digest(path):
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()

    note = {
        "source_filename": source.name, "source_sha256": digest(source),
        "output_filename": output.name, "output_sha256": digest(output), "fps": fps,
        "changes": ["Explicit VFR/CFR conversion to a uniform frame rate; frames may be duplicated or dropped",
                    "Timeline starts at zero", "Re-encoded H.264/yuv420p", "Audio removed",
                    "Dimensions rounded down to even pixels if necessary"],
        "notice": "Analyze and quote times from this output copy. Keep the source and its original attribution/licence. Duplicated frames do not restore missing observations; gaps are not evidence of continuous stationarity.",
    }
    output.with_suffix(".normalization.json").write_text(json.dumps(note, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output


def main():
    parser = argparse.ArgumentParser(description="Создать отдельную MP4 CFR-копию для Yellow Line Guard; исходник сохраняется.")
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--fps", type=float, default=25)
    args = parser.parse_args()
    try:
        output = normalize_video(args.input, args.output, args.fps)
    except ValueError as error:
        parser.error(str(error))
    print(f"Создана отдельная CFR-копия: {output}")
    print("Кадры могли быть повторены или пропущены; звук удалён. Время событий будет относиться к новой копии.")
    print("Повторённые кадры не восстанавливают пропуски наблюдения и не доказывают непрерывную неподвижность.")
    print("Сохраните исходное видео, его атрибуцию и созданный файл .normalization.json.")


if __name__ == "__main__":
    main()
