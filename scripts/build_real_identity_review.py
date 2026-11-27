"""Render existing real-video identity runs and a manual assessment; never run inference.

Assessment v1: {schema_version, title?, annotations_origin, summary?, limitations?: [],
cases: [{id, title, phase, sample_id, scenario_id?, report_sha256?, notes?: [], target_note?,
artifacts?: [{path: repository_relative_path, label}],
verdict: {status, title?, summary?, limitations?: []},
targets: [{label, raw_event_id, notes?}]}]}.
Paths and source clocks come from the frozen phase/plan.json, never from a guessed FPS.
The frozen sample.source.continuous flag defaults to true; false omits continuity claims.
The only copied media is a byte-identical hardlink/copy of the already prepared input.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import html
import json
import math
import os
from pathlib import Path
import re
import shutil
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
STUDY = "real-identity-20261127"
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")
VERDICTS = {
    "passed_separation_with_abstention": "Две остановки разделены; связь отклонена из-за нехватки данных",
    "passed_separation": "Целевые остановки разделены",
    "abstention": "Данных для установления связи недостаточно",
    "failed_merge": "Целевые остановки ошибочно объединены",
    "inconclusive": "Проверка не даёт определённого ответа",
    "pending": "Ручная оценка ещё не выполнена",
}


def esc(value):
    return html.escape(str(value), quote=True)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return "—"
    return f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def clock(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return "—"
    tenths = int((Decimal(str(max(0, value))) * 10).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    whole, decimal = divmod(tenths, 10)
    minutes, seconds = divmod(whole, 60)
    return f"{minutes:02}:{seconds:02},{decimal}"


def safe_name(value, field):
    if not isinstance(value, str) or not SAFE_NAME.fullmatch(value):
        raise ValueError(f"{field}: expected a simple identifier")
    return value


def within(base, value):
    path = (base / value).resolve()
    if not path.is_relative_to(base.resolve()):
        raise ValueError(f"Path outside {base}: {value}")
    return path


def url(path, output):
    return quote(os.path.relpath(path, output), safe="/")


def local_link(path, output, label):
    return f'<a href="{url(path, output)}">{esc(label)}</a>' if path.is_file() else ""


def external_link(value, label):
    if not isinstance(value, str) or urlsplit(value).scheme not in {"http", "https"}:
        return esc(label)
    return f'<a href="{esc(value)}" rel="noreferrer">{esc(label)}</a>'


def paragraphs(values, css=""):
    if isinstance(values, str):
        values = [values]
    return "".join(f'<p class="{css}">{esc(v)}</p>' for v in (values or []))


def preserve_input(source, expected_hash, output, sample_id):
    """Keep source reachable through the existing /outputs mount, without transcoding."""
    if not source.is_file() or digest(source) != expected_hash:
        raise ValueError(f"Frozen source missing or SHA-256 mismatch: {source}")
    destination = output / "evidence" / f"{sample_id}-{expected_hash[:12]}{source.suffix}"
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if digest(destination) != expected_hash:
            raise ValueError(f"Existing evidence has changed: {destination}")
    else:
        try:
            os.link(source, destination)
        except OSError:
            shutil.copyfile(source, destination)
        if digest(destination) != expected_hash:
            raise ValueError(f"Evidence copy mismatch: {destination}")
    return destination


def load_case(case, output):
    case_id = safe_name(case.get("id"), "case id")
    phase = safe_name(case.get("phase"), "phase")
    sample_id = safe_name(case.get("sample_id"), "sample_id")
    verdict = case.get("verdict", {})
    if verdict.get("status") not in VERDICTS:
        raise ValueError(f"{case_id}: unknown verdict status")
    directory = output / phase / sample_id
    attempt_path = directory / "attempt.json"
    attempt = read_json(attempt_path) if attempt_path.is_file() else None
    plan_path = output / phase / "plan.json"
    plan = read_json(plan_path) if plan_path.is_file() else None
    sample = next((s for s in (plan or {}).get("samples", []) if s.get("id") == sample_id), None)
    run = {"case": case, "directory": directory, "attempt": attempt, "plan_path": plan_path,
           "sample": sample, "report": None, "audit": {}, "targets": [], "input": None}
    if not attempt or attempt.get("status") != "completed":
        if verdict["status"] not in {"pending", "inconclusive"}:
            raise ValueError(f"{case_id}: successful/failed-merge verdict requires a completed real run")
        return run
    report_path = directory / "report.json"
    report = read_json(report_path)
    if not isinstance(report.get("events"), list) or not isinstance(report.get("raw_events"), list):
        raise ValueError(f"{case_id}: completed report has no valid event arrays")
    expected_report = case.get("report_sha256")
    if expected_report and digest(report_path) != expected_report:
        raise ValueError(f"{case_id}: manual assessment belongs to a different report SHA-256")
    if not sample or digest(plan_path) != attempt.get("plan_sha256"):
        raise ValueError(f"{case_id}: missing or changed frozen plan")
    source_hash = sample.get("sha256")
    if not source_hash or source_hash != attempt.get("source_sha256") or source_hash != report.get("source_sha256"):
        raise ValueError(f"{case_id}: plan/attempt/report source hashes differ")
    run["input"] = preserve_input(within(ROOT, sample["file"]), source_hash, output, sample_id)
    run["report"] = report
    audit_path = directory / "association.json"
    if audit_path.is_file():
        run["audit"] = read_json(audit_path)
    raw = {event["id"]: event for event in report["raw_events"]}
    for target in case.get("targets", []):
        raw_id = target["raw_event_id"]
        if raw_id not in raw:
            raise ValueError(f"{case_id}: missing target raw event {raw_id}")
        matches = [event for event in report["events"]
                   if raw_id in [segment["id"] for segment in event.get("segments", [])]]
        if len(matches) != 1:
            raise ValueError(f"{case_id}: {raw_id} must belong to exactly one final group")
        run["targets"].append({"spec": target, "raw": raw[raw_id], "final": matches[0]})
    if verdict["status"] in {"passed_separation", "passed_separation_with_abstention", "failed_merge"}:
        targets = run["targets"]
        if (report.get("quality") or {}).get("status") == "not_evaluated":
            raise ValueError(f"{case_id}: pair verdict contradicts not_evaluated video quality")
        dwell = report["config"]["dwell_seconds"]
        if len(targets) != 2 or len({t["raw"]["id"] for t in targets}) != 2:
            raise ValueError(f"{case_id}: pair verdict requires two distinct matched raw episodes")
        if any(t["raw"].get("observed_stationary_seconds", 0) < dwell for t in targets):
            raise ValueError(f"{case_id}: a target episode is below the frozen dwell threshold")
        separate = len({t["final"]["id"] for t in targets}) == 2
        if separate == (verdict["status"] == "failed_merge"):
            raise ValueError(f"{case_id}: verdict contradicts the saved group membership")
    return run


def player(path, output, title, offset, player_id="", clock_label="Исходник"):
    if not path.is_file():
        return '<p class="warning">Видеофайл отсутствует. Событие нельзя проверить по этому клипу.</p>'
    offset_attr = f' data-offset="{offset}"' if isinstance(offset, (float, int)) else ""
    id_attr = f' id="{esc(player_id)}"' if player_id else ""
    return (f'<figure><video controls playsinline preload="none"{id_attr}{offset_attr} data-clock-label="{esc(clock_label)}" '
            f'aria-label="{esc(title)}" src="{url(path, output)}"></video>'
            f'<figcaption>{esc(title)}<output>{esc(clock_label)}: {clock(offset)}</output></figcaption></figure>')


def event_card(event, run, output, focus=None):
    source = run["sample"].get("source", {})
    clock_label = "Составной вход" if source.get("continuous") is False else "Исходник"
    clock_heading = "Шкала составного входа" if source.get("continuous") is False else "Часы исходного файла"
    offset = source.get("clip_start_seconds")
    original_start = event["start_seconds"] + offset if isinstance(offset, (int, float)) else None
    original_end = event["end_seconds"] + offset if isinstance(offset, (int, float)) else None
    observed = event.get("observed_stationary_seconds")
    final = focus["final"] if focus else event
    title = focus["spec"].get("label", event["id"]) if focus else event["id"]
    mapping = f'Исходный эпизод {event["id"]} → итоговая группа {final["id"]}' if focus else f'Итоговая группа {event["id"]}'
    body = f'<article class="event"><h4>{esc(title)}</h4><p class="muted mono">{esc(mapping)}</p>'
    body += (f'<dl><div><dt>Время во входном видео</dt><dd>{clock(event["start_seconds"])}–{clock(event["end_seconds"])}</dd></div>'
             f'<div><dt>{clock_heading}</dt><dd>{clock(original_start)}–{clock(original_end)}</dd></div>'
             f'<div><dt>Наблюдаемая неподвижность</dt><dd>{number(observed)} с</dd></div>'
             f'<div><dt>Интервал между границами</dt><dd>{number(event.get("duration_seconds"))} с</dd></div></dl>')
    if event.get("has_observation_gaps") or len(final.get("segments", [])) > 1:
        body += '<p class="warning">Есть разрывы наблюдения или несколько фрагментов. Непрерывная остановка между ними не доказана; время разрывов не засчитывается.</p>'
    body += f'<button class="seek" data-player="input-{esc(run["case"]["id"])}" data-seek="{esc(event["start_seconds"])}">Открыть этот момент в полном входном видео</button>'
    clip = final.get("clip_path")
    if focus and clip:
        clip_start = final.get("clip_start_seconds")
        clip_offset = offset + clip_start if isinstance(offset, (int, float)) and isinstance(clip_start, (int, float)) else None
        if final.get("clip_is_source_footage") is not True:
            body += '<p class="warning">Отчёт не подтверждает, что этот клип содержит исходные кадры.</p>'
        body += player(within(run["directory"], clip), output, "Сохранённый клип события с контекстом", clip_offset, clock_label=clock_label)
        body += paragraphs(focus["spec"].get("notes"), "muted")
    elif clip:
        body += '<p>' + local_link(within(run["directory"], clip), output, "Открыть сохранённый клип") + '</p>'
    segments = final.get("segments", [])
    body += '<p class="muted">Фрагменты: ' + esc(", ".join(f'{s["id"]} / track {s.get("track_id", "—")}' for s in segments) or "не указаны") + '</p>'
    return body + '</article>'


def audit_panel(run):
    targets = run["targets"]
    selected = {target["raw"]["id"] for target in targets}
    candidates = [c for c in run["audit"].get("candidates", [])
                  if c.get("from_event_id") in selected and c.get("to_event_id") in selected]
    body = '<section class="audit"><h3>Что решил алгоритм о связи</h3>'
    if not candidates:
        return body + '<p class="warning">В журнале не найдено прямой проверки выбранной пары. Отсутствие связи само по себе не доказывает различение машин.</p></section>'
    galleries = run["audit"].get("gallery_source_seconds", {})
    for candidate in candidates:
        old, new = candidate.get("from_event_id"), candidate.get("to_event_id")
        accepted = candidate.get("accepted")
        body += f'<h4>{esc(old)} → {esc(new)}: {"связь принята" if accepted is True else "связь отклонена" if accepted is False else "решение не указано"}</h4>'
        body += f'<p>Причина из журнала: <code>{esc(candidate.get("reason", "не указана"))}</code>.</p>'
        if candidate.get("reason") == "different_or_unverifiable_appearance":
            body += '<p class="warning">Эта причина объединяет различие внешности и невозможность её проверить. Отказ от склейки не доказывает, что алгоритм распознал разные автомобили.</p>'
        if old in galleries and not galleries[old]:
            body += '<p class="warning">Для предыдущего эпизода нет пригодного набора кадров внешности. Сравнение идентичности по этой паре не подтверждено.</p>'
        compact = {k: v for k, v in candidate.items() if k != "frames"}
        compact["stored_bridge_frame_count"] = len(candidate.get("frames", []))
        body += '<details><summary>Доказательства из association.json</summary><pre>' + esc(json.dumps(compact, ensure_ascii=False, indent=2)) + '</pre></details>'
    return body + '</section>'


def case_panel(run, output):
    case, report = run["case"], run["report"]
    verdict = case["verdict"]
    body = f'<section class="case" id="{esc(case["id"])}"><p class="eyebrow">{esc(case["phase"])} / {esc(case["sample_id"])}</p><h2>{esc(case.get("title", case["id"]))}</h2>'
    body += f'<div class="verdict"><strong>{esc(verdict.get("title", VERDICTS[verdict["status"]]))}</strong>{paragraphs(verdict.get("summary"))}</div>'
    body += paragraphs(verdict.get("limitations"), "warning") + paragraphs(case.get("notes"), "muted")
    directory = run["directory"]
    paths = [(run["plan_path"], "Замороженный план"), (directory / "attempt.json", "Статус и параметры запуска"),
             (directory / "report.json", "Полный report.json"), (directory / "raw-events.json", "Исходные эпизоды raw-events.json"),
             (directory / "association.json", "Журнал связей"), (directory / "observations.jsonl", "Наблюдения по кадрам")]
    for artifact in case.get("artifacts", []):
        original = within(ROOT, artifact["path"])
        if not original.is_file():
            raise ValueError(f"Missing declared audit artifact: {original}")
        copied = output / "evidence" / f'{case["id"]}-{original.name}'
        copied.parent.mkdir(parents=True, exist_ok=True)
        if original != copied:
            copied.write_bytes(original.read_bytes())
        paths.append((copied, artifact.get("label", original.name)))
    body += '<nav class="files">' + ' · '.join(filter(None, (local_link(p, output, label) for p, label in paths))) + '</nav>'
    if report is None:
        attempt = run["attempt"] or {}
        status = {"running": "Выполняется", "failed": "Запуск завершился ошибкой", "interrupted": "Запуск прерван"}.get(attempt.get("status"), "Запуск ещё не выполнен")
        return body + f'<p class="warning">{status}. Результата для оценки нет; количество событий не считается равным нулю.</p>{paragraphs(attempt.get("error"), "warning")}</section>'
    source = run["sample"].get("source", {})
    model = report.get("model", {})
    quality = report.get("quality") or {}
    not_evaluated = quality.get("status") == "not_evaluated"
    raw_count = "—" if not_evaluated else len(report["raw_events"])
    final_count = "—" if not_evaluated else len(report["events"])
    body += (f'<div class="metrics"><div><b>{raw_count}</b><span>исходных эпизодов</span></div>'
             f'<div><b>{final_count}</b><span>итоговых карточек</span></div>'
             f'<div><b>{number(report.get("duration_seconds"))} с</b><span>входное видео</span></div>'
             f'<div><b>{number(report.get("sample_fps"))} FPS</b><span>обработка ИИ</span></div></div>')
    body += '<p class="warning">Количество карточек не равно числу автомобилей. Разделение выбранной пары не означает успешную оценку всей записи; полнота детекции и число ошибочных фрагментов здесь не измерены.</p>'
    body += f'<p class="muted">Модель: {esc(model.get("name", "не указана"))}, пакет {esc(model.get("version", "не указан"))}; версия анализа {esc(report.get("analysis_version", "не указана"))}. Файл {esc(report.get("frame_width", "—"))} × {esc(report.get("frame_height", "—"))}, {number(report.get("source_fps"))} FPS.</p>'
    quality_label = {"ok": "Проверка камеры выполнена", "limited": "Запись оценена частично", "not_evaluated": "Запись не оценена"}.get(quality.get("status"), "Качество не измерено")
    body += f'<p class="warning">{quality_label}. Оценено {number(quality.get("evaluated_seconds"))} с; исключено {number(quality.get("excluded_seconds"))} с.</p>'
    for issue in quality.get("issues", []):
        body += f'<p class="muted">{clock(issue.get("start_seconds"))}–{clock(issue.get("end_seconds"))} входного видео: {esc(issue.get("message", issue.get("code", "")))}</p>'
    body += paragraphs(report.get("warnings"), "warning")
    body += '<h3>Целевые эпизоды · исходные кадры</h3><div class="targets">'
    body += ''.join(event_card(target["raw"], run, output, target) for target in run["targets"])
    if not run["targets"]:
        body += paragraphs(case.get("target_note") or "Целевые эпизоды ещё не сопоставлены вручную.", "warning")
    body += '</div>' + audit_panel(run)
    if source.get("continuous", True):
        body += '<h3>Полный непрерывный входной файл</h3><p class="muted">Это весь подготовленный вход анализа. Кнопки меняют позицию воспроизведения; кадры не склеиваются и не повторяются.</p>'
    else:
        body += '<h3>Полный входной файл</h3><p class="muted">Это весь подготовленный вход анализа. Кнопки меняют позицию воспроизведения. Детали соединения/преобразований ниже.</p>'
    offset = source.get("clip_start_seconds")
    body += player(run["input"], output, "Вход анализа · без наложений ИИ", offset, f'input-{case["id"]}',
                   "Составной вход" if source.get("continuous") is False else "Исходник")
    scenario = next((s for s in run["sample"].get("scenarios", []) if s.get("id") == case.get("scenario_id")), {})
    bookmarks = [("Уход", (scenario.get("departure_window_seconds") or [None])[0]),
                 ("Прибытие", (scenario.get("arrival_window_seconds") or [None])[0])]
    bookmarks += [("Пустое место", t) for t in scenario.get("vacancy_check_seconds", [])]
    body += '<div class="bookmarks">' + ''.join(f'<button class="seek" data-player="input-{esc(case["id"])}" data-seek="{t}">{label} · вход {clock(t)}</button>' for label, t in bookmarks if isinstance(t, (int, float))) + '</div>'
    body += '<p class="muted">Смещение часов исходного файла: ' + number(offset) + ' с. ' + esc(source.get("transform", "Преобразования не описаны в плане.")) + '</p>'
    body += paragraphs(source.get("clock_note"), "warning")
    body += '<h3>Источник и условия использования</h3><p>' + external_link(source.get("page"), "Страница автора / набора") + ' · ' + external_link(source.get("download_url"), "Исходная загрузка") + '</p>'
    for extra in source.get("additional_originals", []):
        body += '<p>' + external_link(extra.get("download_url"), "Следующий исходный файл") + '</p>'
    body += paragraphs(source.get("usage", "Условия использования не указаны в замороженном плане."), "muted")
    body += f'<details><summary>Проверка происхождения и параметров</summary><p>SHA-256 входа: <code>{esc(report["source_sha256"])}</code></p><p>SHA-256 отчёта: <code>{digest(directory / "report.json")}</code></p><pre>{esc(json.dumps(report.get("config"), ensure_ascii=False, indent=2))}</pre></details>'
    body += f'<details class="inventory"><summary>Все {len(report["events"])} итоговых карточек — проверить фрагментацию</summary><p class="warning">Это полный вывод запуска, включая повторные фрагменты. Он не представлен как {len(report["events"])} отдельных автомобилей или подтверждённых нарушений.</p><div class="events">'
    body += ''.join(event_card(event, run, output) for event in report["events"])
    return body + '</div></details></section>'


CSS = """
:root{color-scheme:dark;--bg:#111415;--panel:#1a1e20;--line:#343b3e;--text:#e8ebea;--muted:#a6b0b1;--accent:#f1d16b}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:16px/1.6 system-ui,sans-serif}main{max-width:1200px;margin:auto;padding:42px 24px 80px}h1,h2,h3,h4{line-height:1.25;font-weight:650}h1{font-size:clamp(30px,4vw,48px);max-width:850px;margin:16px 0}h2{font-size:29px;margin:12px 0 24px}h3{font-size:21px;margin-top:32px}h4{font-size:17px;margin:0 0 12px}a{color:var(--accent);text-underline-offset:3px;overflow-wrap:anywhere}.eyebrow{font:12px/1.5 ui-monospace,monospace;text-transform:uppercase;letter-spacing:.12em;color:var(--accent)}.lead{max-width:900px;color:#c4cccb;font-size:18px}.case{margin:44px 0 0;border-top:1px solid var(--line);padding-top:28px;min-width:0}.verdict{border-left:3px solid var(--accent);padding:16px 20px;background:#29271d}.verdict strong{font-size:20px}.verdict p:last-child{margin-bottom:0}.warning{color:#e1c88a;background:#27251e;border-left:2px solid #8d7a43;padding:11px 14px}.muted,dt{color:var(--muted)}.mono,code{font-family:ui-monospace,monospace;font-size:13px;overflow-wrap:anywhere}.files{font-size:14px;margin:20px 0;line-height:2}.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:1px;background:var(--line);border:1px solid var(--line);margin:24px 0}.metrics>div{padding:18px;background:var(--panel)}.metrics b{display:block;font-size:28px}.metrics span{font-size:13px;color:var(--muted)}.targets,.events{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}.event{padding:20px;background:var(--panel);border:1px solid var(--line);border-radius:8px;min-width:0}.event .warning{font-size:14px}.event dl{font-size:14px;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.event dl>div{min-width:0}dd{margin:0;font-variant-numeric:tabular-nums}figure{margin:20px 0;background:#090b0c;border:1px solid var(--line);border-radius:8px;overflow:hidden}video{display:block;width:100%;max-height:560px;background:#000;aspect-ratio:4/3}figcaption{padding:10px 14px;font-size:13px;color:var(--muted);display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}output{font-variant-numeric:tabular-nums;color:var(--accent)}button{font:inherit;font-size:13px;line-height:1.5;background:#2c3335;color:var(--text);border:1px solid #4c5659;border-radius:6px;padding:9px 12px;cursor:pointer;text-align:left}button:hover{background:#3b4346}button:focus-visible,a:focus-visible,summary:focus-visible{outline:2px solid var(--accent);outline-offset:4px}.bookmarks{display:flex;flex-wrap:wrap;gap:8px}details{padding:15px 0;border-top:1px solid var(--line);margin-top:18px}summary{cursor:pointer;color:var(--accent);font-weight:600}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px;background:#151819;padding:16px}.inventory>.events{margin-top:20px}.audit{padding:4px 20px 20px;border:1px solid var(--line);margin-top:24px;border-radius:8px}footer{margin-top:40px;color:var(--muted);font-size:13px}@media(max-width:680px){main{padding:26px 16px 50px}.targets,.events{grid-template-columns:minmax(0,1fr)}.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.event{padding:16px}h2{font-size:25px}.event dl{grid-template-columns:minmax(0,1fr)}}
"""
JS = """
const formatClock = value => {
  if (!Number.isFinite(value)) return '—';
  const t = Math.round(Math.max(0, value) * 10);
  return `${String(Math.floor(t / 600)).padStart(2, '0')}:${String(Math.floor(t / 10) % 60).padStart(2, '0')},${t % 10}`;
};
document.querySelectorAll('video').forEach(video => {
  const output = video.closest('figure').querySelector('output');
  const update = () => { output.textContent = video.hasAttribute('data-offset') ? `${video.dataset.clockLabel}: ${formatClock(video.currentTime + Number(video.dataset.offset))}` : 'Часы исходника не установлены'; };
  ['timeupdate', 'loadedmetadata', 'seeked'].forEach(event => video.addEventListener(event, update));
  video.addEventListener('play', () => document.querySelectorAll('video').forEach(other => { if (other !== video) other.pause(); }));
  video.addEventListener('error', () => { output.textContent = 'Не удалось открыть видео — проверьте локальный файл'; });
});
document.querySelectorAll('[data-seek]').forEach(button => button.addEventListener('click', () => {
  const video = document.getElementById(button.dataset.player);
  if (!video) return;
  const seek = () => { video.currentTime = Math.min(Number(button.dataset.seek), Number.isFinite(video.duration) ? video.duration : Infinity); video.pause(); video.scrollIntoView({behavior: 'smooth', block: 'center'}); video.focus({preventScroll: true}); };
  if (video.readyState >= 1) seek();
  else { video.addEventListener('loadedmetadata', seek, {once: true}); video.load(); }
}));
"""


def build(assessment_path, output):
    assessment = read_json(assessment_path)
    if assessment.get("schema_version") != "1.0" or not isinstance(assessment.get("cases"), list):
        raise ValueError("Assessment must declare schema_version 1.0 and cases[]")
    if not assessment.get("annotations_origin"):
        raise ValueError("annotations_origin must state who supplied the manual labels")
    ids = [case.get("id") for case in assessment["cases"]]
    if len(ids) != len(set(ids)):
        raise ValueError("Case IDs must be unique")
    output.mkdir(parents=True, exist_ok=True)
    runs = [load_case(case, output) for case in assessment["cases"]]
    title = assessment.get("title", "Реальные машины · проверка разделения событий")
    body = f'<main><header><p class="eyebrow">Yellow Line Guard / локальный разбор доказательств</p><h1>{esc(title)}</h1>{paragraphs(assessment.get("summary"), "lead")}<p class="muted">Происхождение ручной оценки: {esc(assessment["annotations_origin"])}</p>'
    body += paragraphs(assessment.get("limitations"), "warning") + '</header>'
    body += ''.join(case_panel(run, output) for run in runs)
    body += '<footer>Технические события для проверки. Это не юридическое заключение и не подтверждение номера или личности владельца автомобиля. Сборка HTML не запускает ИИ и не изменяет результаты.</footer></main>'
    local_assessment = output / "assessment.json"
    if assessment_path.resolve() != local_assessment.resolve():
        local_assessment.write_bytes(assessment_path.read_bytes())
    body += f'<div class="files" style="max-width:1152px;margin:0 auto 40px;padding:0 16px">{local_link(local_assessment, output, "Ручная оценка assessment.json")}</div>'
    document = f'<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{esc(title)}</title><style>{CSS}</style></head><body>{body}<script>{JS}</script></body></html>'
    destination = output / "review.html"
    temporary = destination.with_suffix(".html.tmp")
    temporary.write_text(document, encoding="utf-8")
    temporary.replace(destination)
    manifest = {"built_at": datetime.now(timezone.utc).isoformat(), "assessment_sha256": digest(assessment_path),
                "cases": [{"id": r["case"]["id"], "phase": r["case"]["phase"], "sample_id": r["case"]["sample_id"],
                           "report_sha256": digest(r["directory"] / "report.json") if r["report"] else None} for r in runs],
                "generated_media": False, "new_inference": False}
    (output / "review-build.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assessment", type=Path, default=ROOT / "validation" / STUDY / "assessment.json")
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "outputs" / STUDY)
    args = parser.parse_args(argv)
    print(build(args.assessment.resolve(), args.output.resolve()))


if __name__ == "__main__":
    main()
