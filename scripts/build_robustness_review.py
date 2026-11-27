"""Build a local, evidence-linked review of the declared robustness recordings.

No model inference or server is started. Existing source excerpts are reused
when their specification matches. An optional association phase is shown separately.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import hashlib
import html
import json
import os
from pathlib import Path
import shutil
import subprocess
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
STUDY = "robustness-20261127"
EXCERPTS = {
    "slovenia_road": {"start": 34.0, "end": 42.0, "focus": 37.6,
                      "title": "Словения · выброс рамки и повторные эпизоды"},
    "ljubljana_street": {"start": 1.0, "end": 14.0, "focus": 7.0,
                          "title": "Любляна · стоящая машина без события"},
    "cologne_night": {"start": 5.0, "end": 11.0, "focus": 8.0,
                      "title": "Кёльн · камера следует за движущейся машиной"},
}
TITLES = {
    "slovenia_road": "Словения",
    "ljubljana_street": "Любляна",
    "cologne_night": "Кёльн, ночь",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def write_json(path: Path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def escape(value) -> str:
    return html.escape(str(value), quote=True)


def link(path: Path, output: Path, title: str) -> str:
    if not path.is_file():
        return ""
    url = quote(os.path.relpath(path, output), safe="/")
    return f'<a href="{url}">{escape(title)}</a>'


def run_ffmpeg(executable: str, *arguments):
    result = subprocess.run([executable, "-hide_banner", "-loglevel", "error", "-nostdin", *arguments],
                            capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"ffmpeg failed: {result.stderr.strip()[-2500:]}")


def build_excerpt(sample, source_dir: Path, evidence: Path, force: bool):
    import cv2
    import imageio_ffmpeg

    sample_id = sample["id"]
    spec = EXCERPTS[sample_id]
    source = source_dir / sample["filename"]
    source_hash = sha256(source)
    if sample.get("sha256") and sample["sha256"] != source_hash:
        raise ValueError(f"Source hash differs from the frozen manifest: {source}")
    output = evidence / f"{sample_id}-source.mp4"
    thumbnail = evidence / f"{sample_id}-source.jpg"
    attribution = evidence / f"{sample_id}-attribution.json"
    recipe = {"version": 1, "source_sha256": source_hash, "start_seconds": spec["start"],
              "end_seconds": spec["end"], "max_width": 1280, "codec": "H.264", "audio": False,
              "burned_timecode": "original source seconds; output PTS + excerpt start"}
    previous = read_json(attribution)
    cached = (not force and previous and previous.get("recipe") == recipe and output.is_file()
              and thumbnail.is_file() and previous.get("output_sha256") == sha256(output)
              and previous.get("thumbnail_sha256") == sha256(thumbnail))
    if cached:
        return previous

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    # drawtext is included in the pinned imageio-ffmpeg build. The label is an
    # original-source clock, while the excerpt itself still starts at PTS zero.
    clock = f"drawtext=text='SOURCE %{{pts\\:hms\\:{spec['start']}}}':"
    font = Path("/System/Library/Fonts/Supplemental/Arial.ttf")
    if font.is_file():
        clock += f"fontfile='{font}':"
    clock += "fontsize=24:fontcolor=white:box=1:boxcolor=black@0.75:boxborderw=8:x=18:y=18"
    filters = f"scale=w='min(1280,iw)':h=-2,setpts=PTS-STARTPTS,{clock}"
    temporary = output.with_suffix(".partial.mp4")
    try:
        run_ffmpeg(ffmpeg, "-y", "-ss", str(spec["start"]), "-i", str(source),
                   "-t", str(spec["end"] - spec["start"]), "-map", "0:v:0", "-an",
                   "-vf", filters, "-c:v", "libx264", "-preset", "fast", "-crf", "22",
                   "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(temporary))
        temporary.replace(output)
        run_ffmpeg(ffmpeg, "-y", "-ss", str(spec["focus"] - spec["start"]),
                   "-i", str(output), "-frames:v", "1", "-q:v", "3", str(thumbnail))
    finally:
        temporary.unlink(missing_ok=True)

    capture = cv2.VideoCapture(str(output))
    try:
        fps = capture.get(cv2.CAP_PROP_FPS)
        frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        readable, _ = capture.read()
    finally:
        capture.release()
    if not readable or fps <= 0 or frames <= 0 or width > 1280:
        raise ValueError(f"Invalid excerpt: {output}")
    record = {
        "schema_version": "1.0", "sample_id": sample_id, "recipe": recipe,
        "source_filename": source.name, "source_title": sample["name"],
        "source_url": sample["source_url"], "author": sample["author"],
        "source_license": sample["license"], "source_license_url": sample["license_url"],
        "derivative_license": sample["license"], "derivative_license_url": sample["license_url"],
        "source_sha256": source_hash, "source_start_seconds": spec["start"],
        "source_end_seconds": spec["end"], "source_end_is_exclusive": True,
        "output_filename": output.name, "output_sha256": sha256(output),
        "output_size_bytes": output.stat().st_size, "duration_seconds": round(frames / fps, 6),
        "width": width, "height": height, "fps": fps, "frames": frames,
        "thumbnail_filename": thumbnail.name, "thumbnail_sha256": sha256(thumbnail),
        "thumbnail_source_seconds": spec["focus"],
        "changes": ["Trimmed to the specified original-source interval",
                    "Resized to at most 1280 pixels wide, preserving aspect ratio",
                    "Reencoded H.264/yuv420p; audio removed",
                    "Added original-source timestamp overlay; no detection boxes or synthetic zone added"],
        "clock_mapping": "original_source_seconds = excerpt.currentTime + source_start_seconds",
        "notice": "Technical test footage. No claim of a traffic offence. Cologne derivatives retain CC BY-SA 4.0.",
    }
    write_json(attribution, record)
    return record


def load_run(output: Path, phase: str, sample_id: str):
    directory = output / phase / sample_id
    report = read_json(directory / "report.json")
    attempt = read_json(directory / "attempt.json")
    if attempt and attempt.get("status") != "completed":
        return {"directory": directory, "report": None, "attempt": attempt,
                "status": attempt.get("status", "unknown")}
    if report is not None and isinstance(report.get("events"), list):
        return {"directory": directory, "report": report, "attempt": attempt, "status": "completed"}
    return {"directory": directory, "report": None, "attempt": attempt, "status": "pending"}


def status_text(run):
    return {"completed": "Завершён", "running": "Выполняется", "failed": "Ошибка запуска",
            "pending": "Ещё не выполнен"}.get(run["status"], "Статус неизвестен")


def count_text(run):
    report = run["report"]
    if report is None or (report.get("quality") or {}).get("status") == "not_evaluated":
        return "—"
    return str(len(report["events"]))


def number(value):
    return f"{value:.2f}".rstrip("0").rstrip(".") if isinstance(value, (float, int)) else "—"


def coverage_text(report):
    quality = report.get("quality") if report else None
    if not quality:
        return "Не измерялось" if report else "—"
    evaluated = quality.get("evaluated_seconds")
    excluded = quality.get("excluded_seconds")
    duration = report.get("duration_seconds")
    percent = f" ({100 * evaluated / duration:.1f}%)" if isinstance(evaluated, (int, float)) and duration else ""
    return f"{number(evaluated)} с{percent}; исключено {number(excluded)} с"


def artefacts(run, output):
    directory = run["directory"]
    items = [link(directory / "attempt.json", output, "Параметры и статус запуска")]
    if run["report"] is not None:
        items += [link(directory / "report.json", output, "report.json"),
                  link(directory / "observations.jsonl", output, "observations.jsonl")]
    items += [link(directory / "association.json", output, "association.json — доказательства связей"),
              link(directory / "raw-events.json", output, "raw-events.json — исходные эпизоды")]
    if run["status"] == "failed":
        items += [link(directory / "failure.txt", output, "Текст ошибки")]
    return '<nav class="files" aria-label="Артефакты запуска">' + " · ".join(i for i in items if i) + "</nav>"


def player(path: Path, output: Path, title: str, start: float = 0, poster: Path | None = None):
    if not path.is_file():
        return '<p class="pending">Видео ещё не создано.</p>'
    source = quote(os.path.relpath(path, output), safe="/")
    poster_attr = f' poster="{quote(os.path.relpath(poster, output), safe="/")}"' if poster and poster.is_file() else ""
    return (f'<figure class="player"><video controls playsinline preload="metadata" data-offset="{start}"'
            f' aria-label="{escape(title)}"{poster_attr} src="{source}"></video>'
            f'<figcaption>{escape(title)} <output>Исходник {start:.2f} с</output></figcaption></figure>')


def run_panel(run, phase, output):
    report = run["report"]
    body = f'<h4>{escape(phase)} <span class="badge">{escape(status_text(run))}</span></h4>'
    if report is None:
        error = run.get("attempt", {}).get("error") if run.get("attempt") else None
        body += f'<p class="pending">{escape(error or "Здесь появится результат завершённого запуска после повторной сборки страницы.")}</p>'
        return '<div class="run">' + body + artefacts(run, output) + "</div>"
    quality = report.get("quality") or {}
    event_label = "Не оценено" if quality.get("status") == "not_evaluated" else f'{count_text(run)} событий для проверки'
    raw = report.get("raw_events")
    raw_label = f' · исходных эпизодов: {len(raw)}' if isinstance(raw, list) else ""
    body += f'<p><strong>{escape(event_label)}</strong>{raw_label} · {number(report.get("processed_frames"))} кадров детектора · покрытие: {escape(coverage_text(report))}.</p>'
    body += f'<p class="meta">Версия обработки: {escape(report.get("analysis_version", "не записана"))}</p>'
    path = run["directory"] / Path(report.get("annotated_path", "annotated.mp4")).name
    body += player(path, output, f"{phase}: аннотированная запись")
    if quality:
        body += '<p class="quality">' + escape({"ok": "Проверка камеры не исключила интервалы. Это не гарантия распознавания.",
                   "limited": "Часть записи исключена из оценки. Ноль событий не подтверждает отсутствие остановок.",
                   "not_evaluated": "Запись не оценена: условия камеры не прошли проверку."}.get(quality.get("status"), str(quality.get("status")))) + '</p>'
        issues = quality.get("issues", [])
        if issues:
            body += '<details><summary>Исключённые интервалы и причины</summary><ul>'
            body += "".join(f'<li>{number(i.get("start_seconds"))}–{number(i.get("end_seconds"))} с: {escape(i.get("message",i.get("code")))}</li>' for i in issues)
            body += '</ul></details>'
    if report.get("warnings"):
        body += '<p class="quality">' + escape("; ".join(str(x) for x in report["warnings"])) + '</p>'
    return '<div class="run">' + body + artefacts(run, output) + "</div>"


def event_table(run):
    report = run["report"]
    if report is None or not report["events"] or (report.get("quality") or {}).get("status") == "not_evaluated":
        return ""
    rows = []
    for event in report["events"]:
        ids = event.get("raw_track_ids") or [event.get("track_id", "—")]
        segments = event.get("segments") or []
        segment_html = ""
        if segments:
            segment_html = '<details><summary>Фрагменты: ' + str(len(segments)) + '</summary><ol>'
            for segment in segments:
                source_id = f'исходный эпизод {escape(segment["id"])} · ' if segment.get("id") is not None else ""
                segment_html += (f'<li>{source_id}{number(segment.get("start_seconds"))}–{number(segment.get("end_seconds"))} с · '
                                 f'трек {escape(segment.get("track_id", "—"))} · '
                                 f'наблюдалось {number(segment.get("observed_stationary_seconds"))} с'
                                 + ('; внутри есть пропуски' if segment.get("has_observation_gaps") else '') + '</li>')
            segment_html += '</ol>'
            gaps = event.get("observation_gaps") or []
            if gaps:
                segment_html += '<p>Разрывы между фрагментами:</p><ul>'
                segment_html += ''.join(f'<li>{number(gap.get("start_seconds"))}–{number(gap.get("end_seconds"))} с</li>' for gap in gaps)
                segment_html += '</ul>'
            segment_html += '<p>Стояние в разрывах не установлено. Разрывы не входят в наблюдаемую сумму.</p></details>'
        rows.append(f'<tr><td>{escape(event["id"])}{segment_html}</td><td>{escape(", ".join(map(str, ids)))}</td>'
                    f'<td>{number(event.get("start_seconds"))}–{number(event.get("end_seconds"))}</td>'
                    f'<td>{number(event.get("observed_stationary_seconds"))}</td></tr>')
    return ('<details><summary>Список эпизодов последнего завершённого запуска</summary>'
            '<p>Track ID — временный идентификатор трекера. Связь фрагментов не доказывает, что это один автомобиль или что он стоял в разрывах.</p>'
            '<div class="scroll"><table><thead><tr><th>Событие / фрагменты</th><th>Исходные Track ID</th><th>Полный интервал, с</th>'
            '<th>Наблюдалось стояние суммарно, с</th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table></div></details>')


def explanation(sample_id, before, after, replay, association_run=None):
    if sample_id == "slovenia_road":
        replay_sample = next((r for r in (replay or {}).get("results", []) if r.get("sample") == sample_id), None)
        replay_text = (f'Повторное применение правил к сохранённым наблюдениям: {len(replay_sample["before"])} → '
                       f'{len(replay_sample["after"])} эпизодов. Это replay без нового запуска модели.' if replay_sample else
                       'Результат replay ещё отсутствует.')
        actual = (f'Новый полный прогон: {count_text(before)} → {count_text(after)} эпизодов.' if after["report"] else
                  'Новый полный прогон ещё не завершён; ожидаемый результат исправления не выдаётся за измеренный.')
        associated = association_run["report"] if association_run else None
        if associated is not None:
            raw = associated.get("raw_events")
            raw_text = str(len(raw)) if isinstance(raw, list) else "не записано"
            grouped = sum(len(event.get("segments") or []) > 1 for event in associated["events"])
            return (f'<p><strong>37,6 с: частичное перекрытие и выброс рамки.</strong> '
                    f'Первое исправление уменьшало разрывы от одиночного выброса рамки; следующий этап '
                    f'связывает отдельные эпизоды по положению и внешнему виду на неподвижной камере.</p>'
                    f'<p>{escape(replay_text)} {escape(actual)}</p>'
                    f'<p><strong>После связывания:</strong> исходных эпизодов {escape(raw_text)} → '
                    f'{escape(count_text(association_run))} событий для проверки; объединённых событий {grouped}.</p>'
                    '<p class="unresolved"><strong>Связь требует проверки.</strong> Уменьшение числа карточек не доказывает '
                    'тождество автомобилей. Видеофрагмент охватывает полный интервал, но стояние учитывается только '
                    'в наблюдаемых сегментах. Разрывы не начисляют время; непрерывность за перекрытиями не установлена.</p>'
                    + event_table(association_run))
        latest = after if after["report"] else before
        count = len(latest["report"]["events"]) if latest["report"] else None
        repeat = (f'В последнем полном прогоне {count} эпизодов относятся к двум стоящим машинам слева; '
                  f'{max(0,count - 2)} записей сверх одной на машину. Это {count} эпизодов, а не {count} разных машин.'
                  if count else 'Повторы после потери трека ещё требуют проверки.')
        return (f'<p><strong>37,6 с: частичное перекрытие и выброс рамки.</strong> Один неточный bounding box обрывал '
                f'наблюдение стоящей машины. Исправление допускает единичный умеренный выброс, '
                f'не начисляет время неопределённости и не соединяет разные Track ID.</p>'
                f'<p>{escape(replay_text)} {escape(actual)}</p>'
                f'<p class="unresolved"><strong>Остаётся ошибка повторов.</strong> {escape(repeat)} '
                f'Непрерывность за перекрытиями визуально не доказана; автоматически склеивать такие события нельзя.</p>'
                + event_table(latest))
    if sample_id == "ljubljana_street":
        return ('<p><strong>Примерно 1–14 с: чёрная машина справа остаётся на месте.</strong> '
                'Наиболее ясно она видна на 2–14 с; проезжающий фургон частично закрывает её около 9–11 с. '
                'Рядом проезжают серебристая машина и бело-жёлтый фургон — полезные соседние отрицательные примеры.</p>'
                f'<p class="unresolved"><strong>Baseline: {count_text(before)} событий — пропуск стоящей машины.</strong> '
                'Ручное движение камеры и дрожание рамок мешают набрать непрерывное стояние. '
                'Исключение неподходящих интервалов в новой версии честнее показывает ограничение, '
                'но само по себе не исправляет пропуск. Требуется запись с неподвижной камерой или проверенная компенсация её движения.</p>')
    return ('<p><strong>6,5–9,5 с: камера поворачивается вслед за чёрной движущейся машиной.</strong> '
            'Машина остаётся почти в одном месте изображения, хотя едет по дороге. Фон и положение зоны меняются. '
            'Координатная зона первой сцены после поворота уже не описывает тот же участок дороги.</p>'
            f'<p class="unresolved"><strong>Baseline: {count_text(before)} событий не доказывает корректность.</strong> '
            'Нужен явный отказ от оценки неподходящих интервалов и повторная проверка зоны после поворота. '
            'Остановка у красного сигнала в конце записи не является примером нарушения. '
            'Отсутствие ложного события на этом единственном примере не измеряет устойчивость системы.</p>')


CSS = """
:root{color-scheme:dark;--bg:#0d1522;--panel:#152235;--line:#304158;--muted:#b2c1d5;--accent:#7ce0c2;--warn:#ffd38c}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:#eef3fb;font:16px/1.6 system-ui,-apple-system,sans-serif}
main{max-width:1240px;margin:auto;padding:36px 28px 70px}h1{font-size:clamp(28px,4vw,48px);line-height:1.12;margin:10px 0 18px;letter-spacing:-.03em}h2{font-size:26px;line-height:1.25}h3{font-size:21px}h4{font-size:18px;margin:0 0 12px}
a{color:var(--accent);text-underline-offset:3px}a:hover{color:white}a:focus-visible,button:focus-visible,summary:focus-visible{outline:3px solid var(--warn);outline-offset:4px}
.eyebrow{color:var(--accent);font-weight:700;letter-spacing:.14em;font-size:12px}.lede{max-width:900px;font-size:19px;color:var(--muted)}.notice,.quality{border-left:3px solid var(--warn);padding:12px 18px;background:#332a1c;color:#ffe4bb}
.settings,.files,.meta{font-size:13px;color:var(--muted)}.settings{display:flex;flex-wrap:wrap;gap:8px;margin:20px 0}.settings span,.badge{border:1px solid var(--line);padding:4px 9px;border-radius:6px}.badge{font-size:12px;vertical-align:middle;color:var(--muted);font-weight:400}
section{margin-top:32px}.card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:24px;margin:30px 0}.scroll{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:14px;text-align:left}th,td{padding:12px;border-bottom:1px solid var(--line);vertical-align:top}th{font-weight:600;color:var(--muted)}td strong{color:var(--accent)}
.source-grid{display:grid;grid-template-columns:1.1fr 1fr;gap:24px;align-items:start}.comparisons{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:20px;margin-top:24px}.run{min-width:0;background:#101b2b;border-radius:10px;padding:16px}.player{margin:0 0 12px}video{display:block;width:100%;aspect-ratio:16/9;background:#05080c;border-radius:8px}figcaption{display:flex;flex-wrap:wrap;justify-content:space-between;gap:6px;font-size:12px;color:var(--muted);margin-top:7px}output{color:var(--accent);font-variant-numeric:tabular-nums}.pending{color:var(--muted);padding:24px 0}.unresolved{color:#ffe0aa}.files{overflow-wrap:anywhere;margin:14px 0}.credit{font-size:12px;color:var(--muted);overflow-wrap:anywhere}.meta code{font-size:11px;overflow-wrap:anywhere}details{margin:16px 0}summary{cursor:pointer;color:var(--accent)}button{border:1px solid var(--line);background:#21364e;color:#f5f7ff;border-radius:6px;padding:8px 12px;font:inherit;cursor:pointer}.jump{font-size:13px;margin:10px 0}.stamp{font-size:12px;color:var(--muted)}
@media(max-width:800px){main{padding:24px 16px}.card{padding:17px}.source-grid,.comparisons{grid-template-columns:1fr}th,td{padding:9px}h2{font-size:23px}}
"""
JS = """
document.querySelectorAll('video').forEach(video=>{
 const output=video.parentElement.querySelector('output');
 const update=()=>{output.textContent='Исходник '+(Number(video.dataset.offset)+video.currentTime).toFixed(2)+' с';};
 video.addEventListener('timeupdate',update); video.addEventListener('loadedmetadata',update);
});
document.querySelectorAll('[data-jump]').forEach(button=>button.addEventListener('click',()=>{
 const section=button.closest('article'); const t=Number(button.dataset.jump);
 section.querySelectorAll('video').forEach(video=>{
  const seek=()=>{const local=t-Number(video.dataset.offset); if(local>=0&&local<video.duration) video.currentTime=local;};
  if(video.readyState>=1)seek(); else video.addEventListener('loadedmetadata',seek,{once:true});
 });
}));
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data" / "outputs" / STUDY)
    parser.add_argument("--validation-dir", type=Path, default=ROOT / "validation" / STUDY)
    parser.add_argument("--association-phase", default="after-idassociation",
                        help="Optional third evaluation phase, shown when its directory exists")
    parser.add_argument("--force-media", action="store_true", help="Reencode the three source excerpts")
    args = parser.parse_args()
    output = args.output_dir.resolve()
    if not args.association_phase or Path(args.association_phase).name != args.association_phase or args.association_phase in (".", "..", "before", "after"):
        raise SystemExit("--association-phase must name a separate subdirectory.")
    phases = [("before", "До исправлений"), ("after", "После проверки камеры и устойчивости рамок")]
    if (output / args.association_phase).is_dir():
        phases.append((args.association_phase, "После связывания фрагментов треков"))
    evidence = output / "evidence"
    evidence.mkdir(parents=True, exist_ok=True)
    plan = read_json(args.validation_dir / "plan.json")
    annotations = read_json(args.validation_dir / "annotations.json")
    sources = read_json(ROOT / "data" / "samples" / "sources.json")
    if not all((plan, annotations, sources)):
        raise SystemExit("Required plan.json, annotations.json or sources.json is missing or invalid.")
    samples = {s["id"]: s for s in sources["samples"]}
    replay = read_json(output / "engine-jitter-replay.json")
    ui_jobs = {phase: read_json(output / f"{phase}-ui-jobs.json") or {} for phase, _ in phases}
    copied = []
    for original in [args.validation_dir / "plan.json", args.validation_dir / "annotations.json",
                     ROOT / "data" / "samples" / "sources.json", ROOT / "data" / "samples" / "SOURCES.md"]:
        destination = evidence / original.name
        shutil.copyfile(original, destination)
        copied.append({"filename": destination.name, "sha256": sha256(destination),
                       "copied_from": os.path.relpath(original, ROOT)})

    rows, cards, manifest_media, manifest_runs = [], [], [], []
    for declared in plan["samples"]:
        sample_id = declared["id"]
        if sample_id not in EXCERPTS:
            raise ValueError(f"No review excerpt specification for {sample_id}")
        sample = samples[sample_id]
        ref = next(a for a in annotations["samples"] if a["sample_id"] == sample_id)
        if ref["source_sha256"] != sample["sha256"]:
            raise ValueError(f"Annotations refer to a different source: {sample_id}")
        clip = build_excerpt(sample, ROOT / "data" / "samples", evidence, args.force_media)
        manifest_media.append(clip)
        runs = {phase: load_run(output, phase, sample_id) for phase, _ in phases}
        before, after = runs["before"], runs["after"]
        association_run = runs.get(args.association_phase)
        for phase, phase_label in phases:
            run = runs[phase]
            report = run["report"]
            if report and report.get("source_sha256") != sample["sha256"]:
                raise ValueError(f"Report source mismatch: {phase}/{sample_id}")
            if report and any(report.get("config", {}).get(k) != v for k,v in plan["settings"].items()):
                raise ValueError(f"Report settings mismatch: {phase}/{sample_id}")
            if report and report.get("config", {}).get("polygon") != declared["polygon"]:
                raise ValueError(f"Report polygon mismatch: {phase}/{sample_id}")
            manifest_runs.append({"phase": phase, "sample_id": sample_id, "status": run["status"],
                                  "event_count": len(report["events"]) if report else None,
                                  "raw_event_count": len(report["raw_events"]) if report and isinstance(report.get("raw_events"), list) else None,
                                  "analysis_version": report.get("analysis_version") if report else None,
                                  "quality": report.get("quality") if report else None,
                                  "report_sha256": sha256(run["directory"] / "report.json") if report else None,
                                  "observations_sha256": sha256(run["directory"] / "observations.jsonl")
                                  if report and (run["directory"] / "observations.jsonl").is_file() else None})
            rows.append(f'<tr><td><a href="#{sample_id}">{escape(TITLES[sample_id])}</a><br>'
                        f'<small>Исходник {number(sample["duration_seconds"])} с</small></td>'
                        f'<td>{escape(phase_label)}<br><small>{escape(status_text(run))}</small></td>'
                        f'<td><strong>{count_text(run)}</strong></td>'
                        f'<td>{number(report.get("duration_seconds")) if report else "—"}</td>'
                        f'<td>{number(report.get("processed_frames")) if report else "—"}</td>'
                        f'<td>{escape(coverage_text(report))}</td></tr>')
        spec = EXCERPTS[sample_id]
        ui_links = []
        for phase, phase_label in phases:
            run = runs[phase]
            saved_job = ui_jobs[phase].get(sample_id, {})
            saved_url = saved_job.get("url", "")
            if (run["report"] and isinstance(saved_url, str) and saved_url.startswith("/?job=")
                    and saved_job.get("report_sha256") == sha256(run["directory"] / "report.json")):
                ui_links.append(f'<p><a href="{escape(saved_url)}">{escape(phase_label)}: открыть сохранённый прогон в MVP</a>'
                                '<br><span class="meta">Тот же отчёт, без повторного запуска модели. Ссылка работает через локальный сервер.</span></p>')
        credit = (f'<p class="credit">Исходник: <a href="{escape(sample["source_url"])}">{escape(sample["name"])}</a>. '
                  f'Автор: {escape(sample["author"])}. <a href="{escape(sample["license_url"])}">{escape(sample["license"])}</a>. '
                  f'Фрагмент {number(spec["start"])}–{number(spec["end"])} с: обрезка, масштаб до 1280 px, H.264, '
                  f'без звука, добавлен исходный таймкод. Обложка показывает {number(spec["focus"])} с исходника. '
                  f'Фрагмент, аннотированные версии «до/после» и миниатюры сохраняют {escape(sample["license"])}; '
                  'зона, рамки и подписи в аннотированных версиях добавлены для теста. '
                  + link(evidence / f"{sample_id}-attribution.json", output, "Атрибуция и SHA-256") + '</p>')
        sheet = output / "visual" / f"{sample_id}_sheet_1.jpg"
        card = (f'<article class="card" id="{sample_id}"><h2>{escape(spec["title"])}</h2>'
                f'<div class="source-grid"><div>{player(evidence / clip["output_filename"], output, "Фрагмент исходника · без детекций", spec["start"], evidence / clip["thumbnail_filename"])}'
                f'<button type="button" class="jump" data-jump="{spec["focus"]}">Перейти к {number(spec["focus"])} с во всех видео</button>'
                f'{credit}{link(sheet, output, "Контактный лист исходной записи")}</div>'
                f'<div>{explanation(sample_id,before,after,replay,association_run)}</div></div>'
                '<div class="comparisons">' + ''.join(run_panel(runs[phase], label, output) for phase, label in phases)
                + '</div>' + ''.join(ui_links)
                + f'<details class="meta"><summary>Источник и тестовая зона</summary><p>SHA-256: <code>{escape(sample["sha256"])}</code></p>'
                f'<p>Нормализованный полигон: <code>{escape(json.dumps(declared["polygon"]))}</code>. '
                'Зона задана для технической симуляции, а не по реальной запрещающей разметке.</p></details></article>')
        cards.append(card)

    generated_time = datetime.now(timezone.utc)
    generated = generated_time.isoformat(timespec="seconds")
    displayed_time = generated_time.astimezone(ZoneInfo("Asia/Almaty")).strftime("%d.%m.%Y %H:%M:%S") + " (Asia/Almaty)"
    manifest = {"schema_version": "1.0", "generated_at_utc": generated, "study": STUDY,
                "no_model_inference_in_generator": True, "annotation_source": annotations["annotator"],
                "copied_inputs": copied, "phases": [phase for phase, _ in phases],
                "runs": manifest_runs, "media": manifest_media}
    write_json(evidence / "review-manifest.json", manifest)
    settings = plan["settings"]
    links = " · ".join(link(evidence / name, output, label) for name,label in [
        ("plan.json", "Замороженный план"), ("annotations.json", "Визуальные аннотации"),
        ("review-manifest.json", "Манифест проверки"), ("SOURCES.md", "Источники и лицензии")])
    replay_link = link(output / "engine-jitter-replay.json", output, "Replay правил без модели")
    page = f'''<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Yellow Line Guard · разбор трёх записей</title><style>{CSS}</style></head>
<body><main><header><div class="eyebrow">YELLOW LINE GUARD / ROBUSTNESS REVIEW / 27.11.2026</div>
<h1>Что система увидела.<br>И что пока пропустила.</h1>
<p class="lede">Три открытые записи, один набор настроек, сохранённые исходники и результаты. До связывания счётчики означают отдельные эпизоды, после — события для проверки, иногда из нескольких фрагментов. Это не количество уникальных машин и не подтверждённые нарушения.</p>
<div class="notice">Учебная симуляция зоны. Визуальные ориентиры составил ИИ-агент до просмотра выходов модели; независимой человеческой экспертной разметки нет. Здесь нет измеренной precision/recall и нет доказательства готовности к городскому пилоту.</div>
<div class="settings"><span>Порог стояния: {escape(settings['dwell_seconds'])} с</span><span>Детектор: {escape(settings['sample_fps'])} кадров/с</span><span>Порог движения: {escape(settings['motion_threshold'])}</span><span>Confidence: {escape(settings['detector_confidence'])}</span><span>CPU · локальные модели</span></div>
<nav class="files">{links}{' · '+replay_link if replay_link else ''}</nav></header>
<section aria-labelledby="counts"><h2 id="counts">Фактические результаты запусков</h2>
<div class="scroll"><table><thead><tr><th>Запись</th><th>Версия</th><th>События для проверки</th><th>Обработано, с</th><th>Кадры детектора</th><th>Покрытие проверки камеры</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<p class="meta">Покрытие — оценка длительности пригодных интервалов по выбранным кадрам, не метрика качества распознавания. Baseline не измерял его. Знак «—» означает отсутствие завершённого результата либо отказ от оценки, а не ноль событий. Длительность исходника взята из манифеста; длительность обработки — из report.json.</p></section>
{''.join(cards)}
<section><h2>Границы этой проверки</h2><p>Это разбор выбранных записей и регрессионные примеры после исправлений. Они уже использованы для настройки, поэтому не являются независимым тестовым набором. Прежний 20-секундный demo входит в длинную запись Словении и не считается четвёртой независимой сценой.</p>
<p>Два припаркованных автомобиля в Словении дают положительные примеры, проезжающий поток — соседние отрицательные. Ручная камера в Любляне и поворот ночью в Кёльне проверяют ограничения. Интервалы визуальной разметки приблизительны; перекрытия не доказывают непрерывность стояния.</p>
<p>Следующий содержательный шаг — новые записи неподвижных камер, независимая разметка остановок и движения, затем отдельный тест. Успешные unit-тесты и уменьшение числа записей сами по себе этого не заменяют.</p>
<p class="stamp">Страница собрана {escape(displayed_time)}. Генератор не запускает модель. Для обновления выполните <code>.venv/bin/python scripts/build_robustness_review.py</code>.</p></section>
</main><script>{JS}</script></body></html>'''
    (output / "review.html").write_text(page, encoding="utf-8")
    print(json.dumps({"review": str(output / "review.html"), "media": len(manifest_media),
                      "completed_runs": sum(r["status"] == "completed" for r in manifest_runs)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
