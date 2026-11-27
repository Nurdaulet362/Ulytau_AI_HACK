/* Yellow Line Guard. All video and inference requests stay on this server. */
"use strict";

const $ = (id) => document.getElementById(id);
const ui = Object.fromEntries([
  "notice", "notice-text", "notice-close", "sample-select", "sample-description",
  "load-sample", "video-upload", "upload-label", "video-stage", "stage-empty",
  "stage-loading", "preview-image", "zone-overlay", "video-label", "video-label-text",
  "source-badge", "source-info", "video-name", "video-metadata", "sample-note",
  "preview-time", "preview-warning",
  "attribution", "zone-toolbar", "zone-help-text", "point-count", "undo-point",
  "reset-zone", "default-zone", "close-zone", "keyboard-hint", "tab-zone", "tab-result",
  "result-video", "dwell-seconds", "sample-fps", "detector-confidence", "confidence-output",
  "motion-threshold", "start-analysis", "start-hint", "job-progress", "job-status",
  "progress-number", "progress-bar", "job-message", "cancel-analysis", "retry-poll",
  "step-source", "step-zone", "step-review", "results-section", "result-count",
  "run-summary", "event-filters", "event-grid", "results-empty", "results-empty-title",
  "results-empty-text", "result-footnote", "clip-dialog", "clip-title", "clip-video",
  "clip-details", "clip-segments", "clip-link", "clip-error", "close-dialog",
  "result-context", "result-identity", "result-settings", "result-stale", "result-stale-text",
  "restore-result-settings", "result-warnings", "result-quality-title", "result-coverage", "result-warning-list",
  "welcome", "workspace", "app-heading", "main-panel", "sidebar", "sidebar-toggle", "sidebar-close",
  "sidebar-backdrop", "new-analysis", "nav-analysis", "nav-events", "hero-upload", "hero-sample",
  "welcome-loading", "welcome-hint", "current-source-label", "recent-jobs", "recent-empty", "sidebar-sample",
].map((id) => [id, $(id)]));

const state = {
  samples: [], video: null, sample: null, previewReady: false,
  polygon: [], polygonClosed: false, defaultZone: false, loading: false,
  jobId: null, jobStatus: null, busy: false, result: null, mode: "zone",
  pollTimer: null, pollErrors: 0, pollInFlight: false, cancelPending: false,
  filter: "all", eventUpdates: new Set(), keyboardPoint: [0.5, 0.5], showCursor: false,
  resultContext: null, resultJobId: null, resultInvalid: false, creatingJob: false,
  navigation: "analysis",
};
const statusLabels = { pending: "Ожидает проверки", confirmed: "Подтверждено", rejected: "Отклонено" };
const SVG_NS = "http://www.w3.org/2000/svg";
const SESSION_KEY = "yellow-line-guard.session.v1";
const RECENT_KEY = "yellow-line-guard.recent.v1";
const settingFields = { dwell_seconds: "dwell-seconds", sample_fps: "sample-fps", motion_threshold: "motion-threshold", detector_confidence: "detector-confidence" };
const mobileSidebar = window.matchMedia("(max-width: 760px)");
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
const recentStatusLabels = { queued: "В очереди", running: "Обрабатывается", completed: "Анализ завершён", failed: "Ошибка анализа", cancelled: "Остановлен", saved: "Сохранённый запуск" };
const welcomeHint = ui["welcome-hint"].textContent;
let recentJobs = readRecentJobs();

function readRecentJobs() {
  try {
    const saved = JSON.parse(localStorage.getItem(RECENT_KEY));
    if (!Array.isArray(saved)) return [];
    const seen = new Set();
    return saved.filter((job) => {
      if (!job || typeof job.jobId !== "string" || !/^[a-f0-9]{32}$/.test(job.jobId) || seen.has(job.jobId)
          || typeof job.videoId !== "string" || !/^[a-f0-9]{32}$/.test(job.videoId)
          || typeof job.name !== "string" || !job.name.trim() || !Object.hasOwn(recentStatusLabels, job.status)) return false;
      seen.add(job.jobId);
      return true;
    }).slice(0, 6).map((job) => ({ jobId: job.jobId, videoId: job.videoId, name: job.name.slice(0, 240), status: job.status }));
  } catch { return []; }
}

function renderRecentJobs() {
  ui["recent-jobs"].replaceChildren();
  ui["recent-empty"].hidden = recentJobs.length > 0;
  for (const job of recentJobs) {
    const link = document.createElement("a");
    link.className = "recent-job";
    link.href = `/?job=${encodeURIComponent(job.jobId)}`;
    link.dataset.jobId = job.jobId;
    link.dataset.current = String(job.jobId === state.jobId);
    link.title = `${job.name} · ${recentStatusLabels[job.status]}`;
    const name = document.createElement("span");
    name.className = "recent-job-name";
    name.textContent = job.name;
    const status = document.createElement("span");
    status.className = "recent-job-status";
    status.textContent = recentStatusLabels[job.status];
    link.append(name, status);
    if (job.jobId === state.jobId) link.setAttribute("aria-current", "page");
    ui["recent-jobs"].append(link);
  }
}

function rememberJob(jobId = state.jobId, video = state.video, status = state.jobStatus || "saved") {
  if (typeof jobId !== "string" || !/^[a-f0-9]{32}$/.test(jobId)
      || typeof video?.video_id !== "string" || !/^[a-f0-9]{32}$/.test(video.video_id)) return;
  const previous = recentJobs.find((job) => job.jobId === jobId);
  const effectiveStatus = status === "saved" && previous ? previous.status : status;
  const job = { jobId, videoId: video.video_id, name: String(video.name || "Запись с камеры").slice(0, 240), status: Object.hasOwn(recentStatusLabels, effectiveStatus) ? effectiveStatus : "saved" };
  if (recentJobs[0]?.jobId === jobId && JSON.stringify(previous) === JSON.stringify(job)) return;
  recentJobs = [job, ...recentJobs.filter((item) => item.jobId !== jobId)].slice(0, 6);
  try { localStorage.setItem(RECENT_KEY, JSON.stringify(recentJobs)); } catch { /* History is optional. */ }
  renderRecentJobs();
}

function setSidebar(open, returnFocus = true) {
  const active = !!open && mobileSidebar.matches;
  document.body.classList.toggle("sidebar-open", active);
  ui["sidebar-toggle"].setAttribute("aria-expanded", String(active));
  ui["sidebar-backdrop"].hidden = !active;
  ui["main-panel"].inert = active;
  ui.sidebar.inert = mobileSidebar.matches && !active;
  if (active) {
    ui.sidebar.setAttribute("role", "dialog");
    ui.sidebar.setAttribute("aria-modal", "true");
    ui["sidebar-close"].focus();
  } else {
    ui.sidebar.removeAttribute("role");
    ui.sidebar.removeAttribute("aria-modal");
    if (returnFocus && mobileSidebar.matches) ui["sidebar-toggle"].focus();
  }
}

function navigateTo(section) {
  if (section === "events" && ui["nav-events"].disabled) return;
  state.navigation = section;
  setSidebar(false, false);
  refreshShell();
  const target = section === "events" ? ui["results-section"] : state.video ? ui.workspace : ui.welcome;
  target.scrollIntoView({ behavior: reducedMotion.matches ? "auto" : "smooth", block: "start" });
  target.setAttribute("tabindex", "-1");
  target.focus({ preventScroll: true });
}

function refreshShell() {
  const hasVideo = !!state.video;
  const locked = state.busy || state.loading;
  const hasEventsView = !!state.result || state.resultInvalid || state.busy;
  document.body.dataset.hasVideo = hasVideo ? "yes" : "no";
  ui.welcome.hidden = hasVideo;
  ui.workspace.hidden = !hasVideo;
  ui["app-heading"].hidden = !hasVideo;
  ui["results-section"].hidden = !hasVideo && !hasEventsView;
  ui["welcome-loading"].hidden = !state.loading;
  ui["welcome-hint"].textContent = state.loading ? "Готовим кадр для разметки. Это может занять несколько секунд." : welcomeHint;
  ui["hero-upload"].disabled = locked;
  ui["new-analysis"].disabled = locked;
  const canLoadSample = !locked && state.samples.length > 0;
  ui["hero-sample"].disabled = !canLoadSample;
  ui["sidebar-sample"].disabled = !canLoadSample;
  ui["nav-events"].disabled = !hasEventsView;
  if (!hasEventsView) state.navigation = "analysis";
  for (const [id, section] of [["nav-analysis", "analysis"], ["nav-events", "events"]]) {
    ui[id].classList.toggle("active", state.navigation === section);
    ui[id].setAttribute("aria-pressed", String(state.navigation === section));
  }
  ui["current-source-label"].textContent = hasVideo ? state.video.name || "Выбранное видео" : "Видео ещё не выбрано";
  ui["current-source-label"].title = hasVideo ? state.video.name || "Выбранное видео" : "";
  for (const link of ui["recent-jobs"].querySelectorAll("a[data-job-id]")) {
    const current = link.dataset.jobId === state.jobId;
    link.dataset.current = String(current);
    if (current) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
  }
}

function newAnalysis() {
  if (state.busy || state.loading) return;
  rememberJob();
  clearTimeout(state.pollTimer);
  clearMedia(ui["result-video"]);
  clearMedia(ui["clip-video"]);
  if (ui["clip-dialog"].open) ui["clip-dialog"].close();
  Object.assign(state, {
    video: null, sample: null, previewReady: false, polygon: [], polygonClosed: false,
    defaultZone: false, jobId: null, jobStatus: null, result: null, mode: "zone",
    pollTimer: null, pollErrors: 0, cancelPending: false, filter: "all", keyboardPoint: [0.5, 0.5],
    showCursor: false, resultContext: null, resultJobId: null, resultInvalid: false, navigation: "analysis",
  });
  state.eventUpdates.clear();
  ui["video-upload"].value = "";
  ui["preview-image"].removeAttribute("src");
  ui["zone-overlay"].replaceChildren();
  ui["video-label"].hidden = true;
  ui["source-info"].hidden = true;
  ui["source-badge"].textContent = "ВИДЕО НЕ ВЫБРАНО";
  ui["video-stage"].style.removeProperty("aspect-ratio");
  ui["job-progress"].hidden = true;
  ui["retry-poll"].hidden = true;
  for (const id of Object.values(settingFields)) ui[id].value = ui[id].defaultValue;
  ui["confidence-output"].textContent = Number(ui["detector-confidence"].value).toLocaleString("ru-RU", { minimumFractionDigits: 2 });
  clearNotice();
  updateJobURL(null);
  try { localStorage.removeItem(SESSION_KEY); } catch { /* The draft still resets in memory. */ }
  renderResults();
  setMode("zone");
  setSidebar(false, false);
  ui.welcome.scrollIntoView({ behavior: reducedMotion.matches ? "auto" : "smooth", block: "start" });
  ui["hero-upload"].focus({ preventScroll: true });
}

function openExample() {
  if (state.busy || state.loading) return;
  const sample = selectedSample() || state.samples[0];
  if (!sample) return;
  ui["sample-select"].value = String(sample.id);
  state.navigation = "analysis";
  setSidebar(false, false);
  loadVideo(() => api("/api/videos/sample", jsonOptions("POST", { sample_id: sample.id })), sample);
}

function resultIsStale() {
  if (!state.resultContext) return false;
  const context = state.resultContext;
  const config = context.config;
  if (!config || context.videoId !== state.video?.video_id || !state.polygonClosed) return true;
  if (JSON.stringify(config.polygon) !== JSON.stringify(state.polygon)) return true;
  return Object.entries(settingFields).some(([key, id]) => Number(config[key]) !== Number(ui[id].value) || ui[id].value.trim() === "");
}

function resultQuality() {
  if (state.resultInvalid) return "invalid";
  const quality = state.result?.quality;
  return ["ok", "limited", "not_evaluated"].includes(quality?.status) ? quality.status : "ok";
}

function refreshResultContext() {
  const context = state.resultContext;
  ui["result-context"].hidden = !context;
  if (!context) return;
  const result = state.result || {};
  const identity = [`Запуск ${String(context.jobId).slice(0, 8)}`];
  if (context.createdAt) {
    const time = new Date(typeof context.createdAt === "number" ? context.createdAt * 1000 : context.createdAt);
    if (!Number.isNaN(time.getTime())) identity.push(new Intl.DateTimeFormat("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Almaty" }).format(time));
  }
  const version = result.analysis_version || result.pipeline_version || result.engine_version;
  identity.push(version ? `Версия обработки ${version}` : "Версия обработки не записана");
  const model = result.model;
  if (typeof model === "string") identity.push(model);
  else if (model && typeof model === "object") {
    if (model.name) identity.push(String(model.name));
    if (model.version) identity.push(`${model.package || "модель"} ${model.version}`);
  }
  ui["result-identity"].textContent = identity.join(" · ");
  const config = context.config;
  ui["result-settings"].textContent = config
    ? `Условия запуска: остановка от ${formatDuration(config.dwell_seconds)} · ${config.sample_fps} к/с · допуск ${Number(config.motion_threshold).toLocaleString("ru-RU")} · уверенность ${Number(config.detector_confidence).toLocaleString("ru-RU")} · зона ${config.polygon?.length || 0} ${pluralPoints(config.polygon?.length || 0)}`
    : "Условия этого запуска не сохранены.";
  const stale = resultIsStale();
  ui["result-stale"].hidden = !stale;
  ui["result-stale-text"].textContent = config ? "Зона или настройки изменены. Видео и события ниже относятся к предыдущим условиям. Запустите новый анализ, чтобы проверить изменения." : "Не удалось сопоставить этот результат с текущими условиями. Запустите новый анализ.";
  ui["restore-result-settings"].hidden = !config || context.videoId !== state.video?.video_id;
  ui["restore-result-settings"].disabled = state.busy || state.loading;
}

function warningText(warning) {
  const raw = typeof warning === "string" ? warning : warning?.message;
  if (typeof raw !== "string" || !raw.trim()) return "При обработке обнаружено ограничение; проверьте результат вручную.";
  const translations = {
    "Decoding ended before the declared frame count; report covers only decoded frames.": "Видео прочитано не полностью. Результат относится только к прочитанной части.",
    "H.264 encoding failed; the MPEG-4 preview may need an external player.": "Не удалось подготовить видео для браузера. Для просмотра может потребоваться внешний проигрыватель.",
    "FFmpeg is unavailable: preview uses MPEG-4; event clips were not generated.": "Видеофрагменты событий не созданы: компонент подготовки видео недоступен. Полное видео может потребовать внешнего проигрывателя.",
  };
  if (translations[raw]) return translations[raw];
  if (/^Could not write thumbnail for /.test(raw)) return "Для одного из событий не удалось сохранить кадр.";
  if (/^Could not encode clip for /.test(raw)) return "Для одного из событий не удалось сохранить видеофрагмент.";
  return raw;
}

function renderResultWarnings() {
  const result = state.result;
  const quality = resultQuality();
  const messages = [];
  if (state.resultInvalid) messages.push("Сервер не вернул полный результат анализа. Это не означает, что событий нет. Запустите анализ заново.");
  for (const warning of Array.isArray(result?.warnings) ? result.warnings : []) messages.push(warningText(warning));
  for (const issue of Array.isArray(result?.quality?.issues) ? result.quality.issues : []) {
    const start = Number.isFinite(issue.start_seconds) ? formatTime(issue.start_seconds, true) : null;
    const end = Number.isFinite(issue.end_seconds) ? formatTime(issue.end_seconds, true) : null;
    messages.push(`${start ? `${start}${end ? `–${end}` : ""}: ` : ""}${warningText(issue)}`);
  }
  if (result && !result.quality) messages.push("Автоматическая проверка условий съёмки для этого запуска не записана. Убедитесь, что камера неподвижна и зона задана верно.");
  const show = state.resultInvalid || !!result && (messages.length > 0 || quality !== "ok");
  ui["result-warnings"].hidden = !show;
  ui["result-quality-title"].textContent = quality === "not_evaluated" ? "Видео не удалось оценить" : quality === "limited" ? "Видео оценено частично" : quality === "invalid" ? "Результат анализа недоступен" : "Ограничения результата";
  ui["result-warning-list"].replaceChildren();
  for (const message of [...new Set(messages)]) ui["result-warning-list"].append(element("li", "", message));
  const coverage = [];
  if (Number.isFinite(result?.quality?.evaluated_seconds)) coverage.push(`Оценено ${formatDuration(result.quality.evaluated_seconds)}`);
  if (Number.isFinite(result?.quality?.excluded_seconds)) coverage.push(`Исключено ${formatDuration(result.quality.excluded_seconds)}`);
  ui["result-coverage"].textContent = coverage.join(" · ");
  ui["result-coverage"].hidden = coverage.length === 0;
}

function saveSession() {
  if (state.loading) return;
  rememberJob();
  try {
    localStorage.setItem(SESSION_KEY, JSON.stringify({
      video: state.video, sample: state.sample, polygon: state.polygon,
      polygonClosed: state.polygonClosed, defaultZone: state.defaultZone, jobId: state.jobId,
      settings: Object.fromEntries(["dwell-seconds", "sample-fps", "detector-confidence", "motion-threshold"].map((id) => [id, ui[id].value])),
    }));
  } catch { /* Storage can be disabled; the current session still works. */ }
}

function updateJobURL(jobId) {
  const url = new URL(window.location.href);
  if (jobId) url.searchParams.set("job", jobId);
  else url.searchParams.delete("job");
  window.history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
}

function showNotice(message) {
  ui["notice-text"].textContent = message;
  ui.notice.hidden = false;
}

function clearNotice() { ui.notice.hidden = true; }

function describeError(error) {
  return error?.name === "AbortError"
    ? "Сервер не ответил вовремя. Проверьте соединение с локальным приложением."
    : error?.message || "Не удалось выполнить действие. Попробуйте ещё раз.";
}

async function api(path, options = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), options.body instanceof FormData ? 180000 : 30000);
  try {
    let response;
    try {
      response = await fetch(path, { ...options, signal: controller.signal });
    } catch (error) {
      if (error.name === "AbortError") throw error;
      throw new Error("Нет соединения с локальным сервером. Убедитесь, что приложение запущено.");
    }
    let data = {};
    try { data = await response.json(); } catch { /* An empty cancellation response is valid. */ }
    if (!response.ok) {
      let detail = data.detail || data.error || data.message;
      if (Array.isArray(detail)) detail = detail.map((item) => item.msg || "Проверьте параметры.").join(" ");
      if (typeof detail !== "string") detail = `Не удалось выполнить запрос (код ${response.status}).`;
      const error = new Error(detail);
      error.status = response.status;
      throw error;
    }
    return data;
  } finally {
    clearTimeout(timeout);
  }
}

function jsonOptions(method, body) {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

function pluralPoints(number) {
  return number % 10 === 1 && number % 100 !== 11 ? "точка" : number % 10 >= 2 && number % 10 <= 4 && (number % 100 < 12 || number % 100 > 14) ? "точки" : "точек";
}

function pluralEvents(number) {
  return number % 10 === 1 && number % 100 !== 11 ? "событие" : number % 10 >= 2 && number % 10 <= 4 && (number % 100 < 12 || number % 100 > 14) ? "события" : "событий";
}

function formatTime(value, precise = false) {
  const numeric = Number(value);
  const seconds = Number.isFinite(numeric) ? Math.max(0, numeric) : 0;
  // Round once to integer tenths, so binary floats and minute carries stay correct.
  const tenths = Math.round(seconds * 10);
  const wholeSeconds = precise ? Math.floor(tenths / 10) : Math.floor(seconds);
  const hours = Math.floor(wholeSeconds / 3600);
  const minutes = Math.floor(wholeSeconds / 60) % 60;
  const secs = wholeSeconds % 60;
  const time = `${hours ? `${hours}:` : ""}${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  return precise ? `${time},${tenths % 10}` : time;
}

function formatDuration(value) {
  const number = Math.max(0, Number(value) || 0);
  return `${number.toLocaleString("ru-RU", { maximumFractionDigits: 1 })} сек.`;
}

function safeURL(value, localOnly = false) {
  if (typeof value !== "string" || !value) return null;
  try {
    const parsed = new URL(value, window.location.origin);
    if (!["http:", "https:"].includes(parsed.protocol)) return null;
    if (localOnly && parsed.origin !== window.location.origin) return null;
    return parsed.href;
  } catch { return null; }
}

function clearMedia(video) {
  video.pause();
  video.removeAttribute("src");
  video.load();
}

function updateControls() {
  const locked = state.loading || state.busy;
  const canDraw = state.previewReady && !locked && state.mode === "zone";
  ui["sample-select"].disabled = locked || state.samples.length === 0;
  ui["load-sample"].disabled = locked || !ui["sample-select"].value;
  ui["video-upload"].disabled = locked;
  ui["upload-label"].setAttribute("aria-disabled", String(locked));
  ui["undo-point"].disabled = !canDraw || state.polygon.length === 0;
  ui["reset-zone"].disabled = !canDraw || state.polygon.length === 0;
  ui["default-zone"].disabled = !canDraw;
  ui["close-zone"].disabled = !canDraw || state.polygon.length < 3 || state.polygonClosed;
  ui["close-zone"].textContent = state.polygonClosed ? "✓ Зона замкнута" : "◇ Замкнуть зону";
  ui["zone-overlay"].classList.toggle("locked", !canDraw || state.polygonClosed);
  ui["zone-overlay"].setAttribute("aria-disabled", String(!canDraw || state.polygonClosed));
  ui["zone-overlay"].tabIndex = canDraw && !state.polygonClosed ? 0 : -1;
  ui["start-analysis"].disabled = locked || !state.video || !state.previewReady || !state.polygonClosed;
  for (const id of ["dwell-seconds", "sample-fps", "detector-confidence", "motion-threshold"]) ui[id].disabled = locked;
  ui["tab-zone"].disabled = state.loading;
  ui["tab-result"].disabled = !safeURL(state.result?.annotated_video_url, true) || state.loading;
  ui["cancel-analysis"].disabled = state.cancelPending || !state.busy || !state.jobId || state.creatingJob;
  ui["point-count"].textContent = `${state.polygon.length} ${pluralPoints(state.polygon.length)}`;
  ui["stage-loading"].hidden = !state.loading;
  ui["keyboard-hint"].hidden = !state.previewReady || state.mode !== "zone" || state.polygonClosed || locked;
  ui["step-source"].classList.toggle("active", !state.video);
  ui["step-zone"].classList.toggle("active", !!state.video && !state.result);
  ui["step-review"].classList.toggle("active", !!state.result);
  if (state.busy) ui["start-hint"].textContent = "Видео обрабатывается. Это может занять несколько минут.";
  else if (state.loading) ui["start-hint"].textContent = "Подготавливаем выбранное видео.";
  else if (!state.video) ui["start-hint"].textContent = "Сначала выберите видео и замкните зону.";
  else if (!state.polygonClosed) ui["start-hint"].textContent = "Добавьте минимум 3 точки и замкните зону.";
  else ui["start-hint"].textContent = state.result ? "Можно изменить условия и запустить новый анализ." : "Видео и зона готовы к анализу.";

  if (state.mode === "result") ui["zone-help-text"].textContent = resultIsStale() ? "Показан анализ предыдущих условий. Изменения зоны и настроек ещё не применены." : resultQuality() === "not_evaluated" ? "Оценить остановки не удалось. Причины указаны в ограничениях результата ниже." : resultQuality() === "limited" ? "Оценена только часть видео. Проверьте исключённые интервалы и события ниже." : "Результат обработки. Откройте событие ниже, чтобы проверить фрагмент.";
  else if (!state.previewReady) ui["zone-help-text"].textContent = "Выберите видео, чтобы задать зону.";
  else if (state.busy) ui["zone-help-text"].textContent = "Зона зафиксирована на время анализа.";
  else if (state.polygonClosed) ui["zone-help-text"].textContent = state.defaultZone ? "Условная зона готова. Проверьте её положение перед анализом." : "Зона готова. Можно начинать анализ.";
  else ui["zone-help-text"].textContent = state.polygon.length < 3 ? "Отметьте границы зоны кликами по кадру: минимум 3 точки." : "Добавьте точки или нажмите «Замкнуть зону».";
  refreshResultContext();
  refreshShell();
}

function svgElement(name, attributes) {
  const node = document.createElementNS(SVG_NS, name);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  return node;
}

function drawZone() {
  const svg = ui["zone-overlay"];
  svg.replaceChildren();
  if (!state.video) return;
  const width = Number(state.video.width);
  const height = Number(state.video.height);
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  const points = state.polygon.map(([x, y]) => `${x * width},${y * height}`).join(" ");
  if (points) svg.append(svgElement(state.polygonClosed ? "polygon" : "polyline", {
    points, fill: state.polygonClosed ? "#e7d65f25" : "none", stroke: "#eddd6b",
    "stroke-width": 2, "vector-effect": "non-scaling-stroke", "stroke-linejoin": "round",
    ...(state.polygonClosed ? {} : { "stroke-dasharray": "7 4" }),
  }));
  const dotRadius = Math.max(4, width / Math.max(1, svg.getBoundingClientRect().width) * 4);
  state.polygon.forEach(([x, y], index) => {
    svg.append(svgElement("circle", { cx: x * width, cy: y * height, r: dotRadius, fill: index === 0 ? "#eddd6b" : "#182013", stroke: "#eddd6b", "stroke-width": 1.5, "vector-effect": "non-scaling-stroke" }));
  });
  if (state.showCursor && !state.polygonClosed && !state.busy) {
    const [x, y] = state.keyboardPoint;
    const length = dotRadius * 2.4;
    svg.append(svgElement("path", { d: `M${x * width - length},${y * height}h${length * 2}M${x * width},${y * height - length}v${length * 2}`, stroke: "#fff", "stroke-width": 1.5, "vector-effect": "non-scaling-stroke" }));
  }
  ui["video-label"].hidden = state.polygon.length === 0 || state.mode !== "zone";
  ui["video-label-text"].textContent = state.defaultZone ? "Условная зона" : state.polygonClosed ? "Зона наблюдения" : "Разметка зоны";
  updateControls();
}

function addPoint(point) {
  if (!state.previewReady || state.polygonClosed || state.busy || state.loading || state.mode !== "zone") return;
  if (state.polygon.length >= 20) { showNotice("Для одной зоны достаточно 20 точек. Замкните зону или отмените лишнюю точку."); return; }
  const previous = state.polygon.at(-1);
  if (previous && Math.hypot(point[0] - previous[0], point[1] - previous[1]) < 0.005) return;
  state.polygon.push(point.map((coordinate) => Math.max(0, Math.min(1, coordinate))));
  state.defaultZone = false;
  clearNotice();
  drawZone();
  saveSession();
}

function polygonIsValid(points) {
  const n = points.length;
  if (n < 3) return false;
  let twiceArea = 0;
  for (let i = 0; i < n; i++) { const a = points[i], b = points[(i + 1) % n]; twiceArea += a[0] * b[1] - b[0] * a[1]; }
  if (Math.abs(twiceArea) < 0.002) return false;
  const cross = (a, b, c) => (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
  const onSegment = (a, b, c) => Math.abs(cross(a, b, c)) < 1e-8 && c[0] >= Math.min(a[0], b[0]) - 1e-8 && c[0] <= Math.max(a[0], b[0]) + 1e-8 && c[1] >= Math.min(a[1], b[1]) - 1e-8 && c[1] <= Math.max(a[1], b[1]) + 1e-8;
  const intersect = (a, b, c, d) => cross(a, b, c) * cross(a, b, d) < 0 && cross(c, d, a) * cross(c, d, b) < 0 || onSegment(a, b, c) || onSegment(a, b, d) || onSegment(c, d, a) || onSegment(c, d, b);
  for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
    if (j === i + 1 || i === 0 && j === n - 1) continue;
    if (intersect(points[i], points[(i + 1) % n], points[j], points[(j + 1) % n])) return false;
  }
  return true;
}

function closePolygon() {
  if (state.polygon.length < 3 || state.busy || state.loading || state.polygonClosed) return;
  if (!polygonIsValid(state.polygon)) { showNotice("Границы зоны пересекаются или зона слишком мала. Отмените последнюю точку либо задайте зону заново."); return; }
  state.polygonClosed = true;
  state.showCursor = false;
  clearNotice();
  drawZone();
  saveSession();
}

function setMode(mode) {
  if (mode === "result" && !safeURL(state.result?.annotated_video_url, true)) return;
  state.mode = mode;
  ui["tab-zone"].classList.toggle("active", mode === "zone");
  ui["tab-result"].classList.toggle("active", mode === "result");
  ui["tab-zone"].setAttribute("aria-pressed", String(mode === "zone"));
  ui["tab-result"].setAttribute("aria-pressed", String(mode === "result"));
  ui["preview-image"].hidden = !state.previewReady || mode !== "zone";
  // SVGElement does not reflect `.hidden` to the HTML attribute in all browsers.
  ui["zone-overlay"].toggleAttribute("hidden", !state.previewReady || mode !== "zone");
  ui["result-video"].hidden = mode !== "result";
  ui["stage-empty"].hidden = state.previewReady || mode === "result";
  if (mode !== "result") ui["result-video"].pause();
  drawZone();
  updateControls();
}

function renderPreviewInfo(video) {
  const seconds = video?.preview_seconds;
  ui["preview-time"].textContent = typeof seconds === "number" && Number.isFinite(seconds) && seconds >= 0
    ? `Кадр для зоны: ${seconds.toLocaleString("ru-RU", { maximumFractionDigits: 3 })} с от начала выбранного видео.`
    : "Кадр для зоны: временная метка не определена.";
  const warning = typeof video?.preview_warning === "string" ? video.preview_warning.trim() : "";
  ui["preview-warning"].textContent = warning;
  ui["preview-warning"].hidden = !warning;
}

function sourceAttribution(source) {
  const info = source && typeof source === "object" ? source : {};
  const url = safeURL(info.source_url || info.url || (typeof source === "string" ? source : null));
  ui.attribution.replaceChildren();
  if (url) {
    const link = document.createElement("a"); link.href = url; link.target = "_blank"; link.rel = "noopener noreferrer"; link.textContent = "Источник видео ↗"; ui.attribution.append(link);
  }
  const appendSeparator = () => { if (ui.attribution.textContent) ui.attribution.append(document.createTextNode(" · ")); };
  if (typeof info.author === "string" && info.author.trim()) { appendSeparator(); ui.attribution.append(document.createTextNode(info.author)); }
  if (typeof info.license === "string" && info.license.trim()) {
    appendSeparator();
    const licenseURL = safeURL(info.license_url);
    if (licenseURL) { const license = document.createElement("a"); license.href = licenseURL; license.target = "_blank"; license.rel = "noopener noreferrer"; license.textContent = info.license; ui.attribution.append(license); }
    else ui.attribution.append(document.createTextNode(info.license));
  }
  if (Number.isFinite(info.source_start_seconds) && Number.isFinite(info.source_end_seconds)) { appendSeparator(); ui.attribution.append(document.createTextNode(`Фрагмент ${info.source_start_seconds}–${info.source_end_seconds} с`)); }
  if (Array.isArray(info.changes) && info.changes.length) {
    const adaptations = [];
    if (info.changes.some((change) => /resiz/i.test(change)) && Number(info.height)) adaptations.push(`${info.height}p`);
    if (info.changes.some((change) => /re-encod/i.test(change))) adaptations.push("перекодировано в MP4");
    if (info.changes.some((change) => /removed audio/i.test(change))) adaptations.push("без звука");
    if (adaptations.length) { appendSeparator(); ui.attribution.append(document.createTextNode(adaptations.join(", "))); }
  }
  ui.attribution.hidden = !ui.attribution.textContent;
}

function loadPreview(url) {
  return new Promise((resolve, reject) => {
    const image = new Image();
    let timeout;
    const finish = (error) => {
      clearTimeout(timeout); image.onload = null; image.onerror = null;
      if (error) reject(error);
      else { ui["preview-image"].src = url; resolve(); }
    };
    image.onload = () => finish();
    image.onerror = () => finish(new Error("Не удалось открыть кадр для разметки. Выберите файл заново или попробуйте другой формат."));
    timeout = setTimeout(() => finish(new Error("Кадр для разметки не загрузился вовремя. Выберите видео ещё раз.")), 30000);
    image.src = url;
  });
}

async function loadVideo(request, sample = null) {
  if (state.busy || state.loading) return;
  state.loading = true;
  clearNotice();
  updateControls();
  try {
    const data = await request();
    const preview = safeURL(data.preview_url, true);
    if (!data.video_id || !preview || !Number.isFinite(Number(data.width)) || !Number.isFinite(Number(data.height)) || data.width <= 0 || data.height <= 0) throw new Error("Сервер вернул неполные данные видео. Попробуйте другой файл.");
    // Preserve the previous source until the server has accepted the new one.
    await loadPreview(preview);
    clearTimeout(state.pollTimer);
    rememberJob();
    state.video = data;
    state.sample = sample;
    syncSampleToVideo();
    state.previewReady = true;
    state.result = null;
    state.resultContext = null;
    state.resultJobId = null;
    state.resultInvalid = false;
    state.jobId = null;
    state.jobStatus = null;
    updateJobURL(null);
    state.polygon = [];
    state.polygonClosed = false;
    state.defaultZone = false;
    state.showCursor = false;
    state.filter = "all";
    state.navigation = "analysis";
    ui["video-stage"].style.aspectRatio = `${data.width} / ${data.height}`;
    ui["source-info"].hidden = false;
    ui["video-name"].textContent = data.name || "Выбранное видео";
    ui["video-metadata"].textContent = `${data.width} × ${data.height} · ${formatTime(data.duration_seconds)}`;
    renderPreviewInfo(data);
    ui["source-badge"].textContent = sample ? "УЧЕБНЫЙ ПРИМЕР" : "ВАША ЗАПИСЬ";
    ui["sample-note"].hidden = !sample;
    sourceAttribution(data.source || sample);
    ui["job-progress"].hidden = true;
    ui["retry-poll"].hidden = true;
    clearMedia(ui["result-video"]);
    renderResults();
    setMode("zone");
  } catch (error) {
    showNotice(describeError(error));
    // If preview loading failed, avoid drawing over a frame from another source.
    if (!state.previewReady) {
      state.video = null;
      state.polygon = [];
      state.polygonClosed = false;
      ui["source-info"].hidden = true;
      ui["source-badge"].textContent = "ВИДЕО НЕ ВЫБРАНО";
      setMode("zone");
    }
  } finally {
    state.loading = false;
    ui["video-upload"].value = "";
    updateControls();
    saveSession();
  }
}

function selectedSample() { return state.samples.find((sample) => String(sample.id) === ui["sample-select"].value); }

function syncSampleToVideo() {
  const sourceId = state.video?.source?.id ?? state.sample?.id;
  const sample = state.samples.find((candidate) => String(candidate.id) === String(sourceId));
  if (!sample) return;
  ui["sample-select"].value = String(sample.id);
  updateSampleDescription();
}

function updateSampleDescription() {
  const sample = selectedSample();
  ui["sample-description"].textContent = sample?.description || "Учебное видео для знакомства с анализом.";
  updateControls();
}

async function loadSamples() {
  try {
    const data = await api("/api/samples");
    state.samples = Array.isArray(data.samples) ? data.samples.filter((sample) => sample && sample.id != null) : [];
    ui["sample-select"].replaceChildren();
    for (const sample of state.samples) {
      const option = document.createElement("option"); option.value = String(sample.id); option.textContent = sample.name || String(sample.id); ui["sample-select"].append(option);
    }
    if (!state.samples.length) {
      const option = document.createElement("option"); option.value = ""; option.textContent = "Примеры пока недоступны"; ui["sample-select"].append(option);
      ui["sample-description"].textContent = "Выберите свою запись, чтобы начать анализ.";
    } else {
      updateSampleDescription();
      syncSampleToVideo();
    }
  } catch (error) {
    ui["sample-select"].replaceChildren(new Option("Примеры недоступны", ""));
    ui["sample-description"].textContent = "Не удалось получить список. Можно выбрать свою запись или обновить страницу.";
    showNotice(describeError(error));
  } finally { updateControls(); }
}

function readSettings() {
  const fields = ["dwell-seconds", "sample-fps", "detector-confidence", "motion-threshold"];
  for (const id of fields) {
    if (ui[id].value.trim() === "" || !ui[id].checkValidity() || !Number.isFinite(Number(ui[id].value))) {
      ui[id].reportValidity(); ui[id].focus(); throw new Error("Проверьте параметры анализа: значение должно находиться в допустимом диапазоне.");
    }
  }
  return { dwell_seconds: Number(ui["dwell-seconds"].value), sample_fps: Number(ui["sample-fps"].value), motion_threshold: Number(ui["motion-threshold"].value), detector_confidence: Number(ui["detector-confidence"].value), device: "cpu" };
}

function showProgress(status, value, message) {
  const percentage = Math.round(Math.max(0, Math.min(1, Number(value) || 0)) * 100);
  const labels = { queued: "В очереди", running: "Анализ видео", completed: "Анализ завершён", failed: "Анализ не завершён", cancelled: "Анализ остановлен" };
  ui["job-progress"].hidden = false;
  ui["job-status"].textContent = labels[status] || "Подготовка";
  ui["progress-number"].textContent = `${percentage}%`;
  ui["progress-bar"].value = percentage;
  ui["job-message"].textContent = message || (status === "queued" ? "Задание ожидает обработки." : "Обрабатываем кадры видео.");
  ui["cancel-analysis"].hidden = !["running", "queued"].includes(status);
}

async function startAnalysis() {
  if (state.busy || state.loading || !state.video || !state.previewReady || !state.polygonClosed) return;
  let settings;
  try { settings = readSettings(); } catch (error) { showNotice(describeError(error)); return; }
  state.busy = true;
  state.creatingJob = true;
  state.cancelPending = false;
  ui["cancel-analysis"].textContent = "Остановить анализ";
  state.pollErrors = 0;
  clearNotice();
  showProgress("queued", 0, "Создаём задание анализа…");
  ui["retry-poll"].hidden = true;
  updateControls();
  try {
    const response = await api("/api/jobs", jsonOptions("POST", { video_id: state.video.video_id, polygon: state.polygon, ...settings }));
    if (!response.job_id) throw new Error("Сервер не вернул номер задания. Попробуйте начать анализ ещё раз.");
    state.jobId = response.job_id;
    updateJobURL(response.job_id);
    state.jobStatus = "queued";
    state.result = null;
    state.resultContext = null;
    state.resultJobId = null;
    state.resultInvalid = false;
    state.filter = "all";
    saveSession();
    clearMedia(ui["result-video"]);
    setMode("zone");
    renderResults();
    schedulePoll(0);
  } catch (error) {
    state.busy = false;
    showProgress("failed", 0, describeError(error));
    showNotice(describeError(error));
  } finally { state.creatingJob = false; updateControls(); }
}

function schedulePoll(delay = 1000) {
  clearTimeout(state.pollTimer);
  if (state.busy && state.jobId) state.pollTimer = setTimeout(pollJob, delay);
}

async function pollJob() {
  if (!state.busy || !state.jobId || state.pollInFlight) return;
  state.pollInFlight = true;
  const jobId = state.jobId;
  try {
    const data = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
    if (state.jobId !== jobId) return;
    state.pollErrors = 0;
    state.jobStatus = data.status;
    if (data.video_id === state.video?.video_id) rememberJob(jobId, state.video, data.status);
    ui["retry-poll"].hidden = true;
    showProgress(data.status, data.progress, data.message);
    if (data.status === "completed") {
      state.busy = false;
      const result = data.result || {};
      state.resultInvalid = !data.result || !Array.isArray(data.result.events);
      state.resultJobId = jobId;
      state.resultContext = { jobId, videoId: data.video_id, createdAt: data.created_at, config: result.config || data.config || null };
      state.result = { ...result, events: Array.isArray(result.events) ? result.events : [] };
      state.result.events = state.result.events.map((event) => ({ ...event, status: Object.hasOwn(statusLabels, event.status) ? event.status : "pending" }));
      const annotatedURL = safeURL(result.annotated_video_url, true);
      if (annotatedURL) { ui["result-video"].src = annotatedURL; setMode("result"); }
      const quality = resultQuality();
      showProgress("completed", 1, state.resultInvalid ? "Результат анализа недоступен. Попробуйте запустить обработку заново." : quality === "not_evaluated" ? "Оценить видео не удалось. Причина указана в ограничениях результата." : quality === "limited" ? "Оценена только часть видео. Проверьте исключённые интервалы и ограничения." : data.message || "Откройте найденные события и отметьте результат проверки.");
      if (state.resultInvalid) showNotice("Сервер не вернул полный результат анализа. Попробуйте запустить его ещё раз.");
      renderResults();
    } else if (data.status === "failed" || data.status === "cancelled") {
      state.busy = false;
      const error = typeof data.error === "string" ? data.error : "Не удалось обработать видео. Проверьте файл и попробуйте снова.";
      showProgress(data.status, data.progress, data.status === "failed" ? error : data.message || "Можно изменить настройки и запустить анализ заново.");
      if (data.status === "failed") showNotice(error);
      renderResults();
    } else if (!["queued", "running"].includes(data.status)) {
      throw new Error("Сервер вернул неизвестное состояние задания.");
    }
  } catch (error) {
    if (error.status === 404) {
      state.busy = false;
      state.jobStatus = "failed";
      state.jobId = null;
      showProgress("failed", 0, "Сохранённое задание не найдено. Выберите видео и начните анализ заново.");
      showNotice("Сохранённое задание больше недоступно. Можно запустить новый анализ.");
      saveSession();
      renderResults();
      return;
    }
    state.pollErrors++;
    ui["job-message"].textContent = `${describeError(error)} ${state.pollErrors < 3 ? "Повторяем запрос…" : "Обработка на сервере могла продолжиться."}`;
    if (state.pollErrors >= 3) ui["retry-poll"].hidden = false;
  } finally {
    state.pollInFlight = false;
    updateControls();
    if (state.busy && state.pollErrors < 3) schedulePoll(state.pollErrors ? 2000 : 1000);
  }
}

async function cancelAnalysis() {
  if (!state.busy || !state.jobId || state.cancelPending) return;
  state.cancelPending = true;
  ui["cancel-analysis"].textContent = "Останавливаем…";
  updateControls();
  try {
    await api(`/api/jobs/${encodeURIComponent(state.jobId)}/cancel`, { method: "POST" });
    ui["job-message"].textContent = "Запрос на остановку отправлен. Ожидаем ответа обработки.";
    state.pollErrors = 0;
    schedulePoll(200);
  } catch (error) {
    state.cancelPending = false;
    showNotice(describeError(error));
  } finally {
    if (!state.cancelPending) ui["cancel-analysis"].textContent = "Остановить анализ";
    updateControls();
  }
}

function element(name, className, text) {
  const node = document.createElement(name);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function eventButton(text, className, event, status) {
  const button = element("button", `button ${className}`, text);
  button.disabled = state.eventUpdates.has(String(event.id));
  button.setAttribute("aria-label", `${text}: событие ${event.id}, начало ${formatTime(event.start_seconds)}`);
  button.addEventListener("click", () => updateEvent(event.id, status));
  return button;
}

function eventSegments(event) {
  return Array.isArray(event.segments) ? event.segments.filter((segment) => segment && typeof segment === "object") : [];
}

function eventTracks(event) {
  const ids = Array.isArray(event.raw_track_ids) && event.raw_track_ids.length ? event.raw_track_ids : eventSegments(event).map((segment) => segment.track_id);
  const known = ids.length ? ids : [event.track_id];
  return [...new Set(known.filter((id) => id != null))].map((id) => `#${id}`).join(", ");
}

function eventObservedText(event) {
  return Number.isFinite(event.observed_stationary_seconds) ? formatDuration(event.observed_stationary_seconds) : "время не записано";
}

function eventHasGaps(event) {
  return !!event.has_observation_gaps || (Array.isArray(event.observation_gaps) && event.observation_gaps.length > 0) || eventSegments(event).some((segment) => segment.has_observation_gaps);
}

function segmentDetails(event, expanded = false) {
  const segments = eventSegments(event);
  if (!segments.length) return null;
  const details = element("details", "segment-details");
  details.open = expanded;
  details.append(element("summary", "", `Фрагменты наблюдения: ${segments.length}`));
  const list = element("ol");
  segments.forEach((segment) => {
    const item = element("li");
    if (segment.id != null) item.append(element("span", "segment-source", `Исходный эпизод: ${segment.id}`));
    item.append(element("span", "segment-time", `${formatTime(segment.start_seconds, true)}–${formatTime(segment.end_seconds, true)}${segment.track_id != null ? ` · трек #${segment.track_id}` : ""}`));
    item.append(element("span", "segment-observed", `Наблюдалось ${eventObservedText(segment)}${segment.has_observation_gaps ? "; внутри фрагмента есть пропуски" : ""}`));
    list.append(item);
  });
  details.append(list);
  const gaps = Array.isArray(event.observation_gaps) ? event.observation_gaps : [];
  if (gaps.length) {
    details.append(element("p", "segment-gap-label", "Разрывы между фрагментами:"));
    const gapList = element("ul", "segment-gaps");
    gaps.forEach((gap) => gapList.append(element("li", "", `${formatTime(gap.start_seconds, true)}–${formatTime(gap.end_seconds, true)}`)));
    details.append(gapList);
  }
  if (eventHasGaps(event)) details.append(element("p", "event-partial", "Стояние в разрывах не установлено. Разрывы не входят в суммарное наблюдаемое время."));
  return details;
}

function createEventCard(event, index) {
  const card = element("article", "event-card");
  const clipURL = safeURL(event.clip_url, true);
  const imageURL = safeURL(event.thumbnail_url, true);
  const thumb = element(clipURL ? "button" : "div", "event-thumbnail");
  if (clipURL) {
    thumb.setAttribute("aria-label", `Открыть фрагмент события ${index + 1}, начало ${formatTime(event.start_seconds)}`);
    thumb.addEventListener("click", () => openClip(event, index));
  }
  if (imageURL) {
    const image = element("img"); image.src = imageURL; image.alt = `Кадр события ${index + 1}`; image.loading = "lazy";
    image.addEventListener("error", () => { image.remove(); thumb.prepend(element("span", "thumbnail-placeholder", "Предпросмотр недоступен")); }, { once: true });
    thumb.append(image);
  } else thumb.append(element("span", "thumbnail-placeholder", "Предпросмотр недоступен"));
  if (clipURL) { const play = element("span", "event-play", "▶"); play.setAttribute("aria-hidden", "true"); thumb.append(play); }
  thumb.append(element("span", "event-timestamp", `${formatTime(event.start_seconds, true)} — ${formatTime(event.end_seconds, true)}`));
  const body = element("div", "event-body");
  const title = element("div", "event-title-row");
  title.append(element("h3", "", `Событие ${String(index + 1).padStart(2, "0")}`), element("span", `event-status ${event.status}`, statusLabels[event.status] || statusLabels.pending));
  body.append(title);
  const segments = eventSegments(event);
  const linked = segments.length > 1;
  const tracks = eventTracks(event);
  body.append(element("p", "event-meta", `${tracks ? `Треки ${tracks} · ` : ""}Наблюдалось стояние${linked ? " суммарно" : ""} ${eventObservedText(event)}`));
  body.append(element("p", "event-meta", `Полный интервал события: ${formatDuration(event.duration_seconds)}`));
  const standardReason = eventHasGaps(event) ? "Наблюдались фрагменты стояния в заданной зоне; непрерывность за разрывами не установлена." : "Наблюдаемое стояние в заданной зоне достигло выбранного порога.";
  const reason = linked ? `Связаны фрагменты наблюдения: ${segments.length}. Проверьте, что в них один автомобиль. Связь по внешнему виду не доказывает непрерывного стояния.` : event.reason === "stationary_in_configured_zone" ? standardReason : event.reason;
  body.append(element("p", "event-reason", typeof reason === "string" && reason ? reason : standardReason));
  if (eventHasGaps(event)) body.append(element("p", "event-partial", "Есть разрывы наблюдения. Их длительность не засчитана как стояние."));
  const details = segmentDetails(event);
  if (details) body.append(details);
  if (event.observation_status === "uncertain") body.append(element("p", "event-partial", "Конец остановки не подтверждён: наблюдение за объектом прервалось."));
  if (!clipURL) body.append(element("p", "event-partial", "Видеофрагмент недоступен. Проверьте событие на полном видео."));
  const actions = element("div", "event-actions");
  if (event.status !== "confirmed") actions.append(eventButton("Подтвердить", "button-confirm", event, "confirmed"));
  if (event.status !== "rejected") actions.append(eventButton("Отклонить", "button-outline", event, "rejected"));
  if (event.status !== "pending") actions.append(eventButton("Вернуть к проверке", "button-subtle", event, "pending"));
  body.append(actions);
  card.append(thumb, body);
  return card;
}

function renderResults() {
  ui["event-grid"].replaceChildren();
  const result = state.result;
  const quality = resultQuality();
  const canReportEvents = !state.resultInvalid && quality !== "not_evaluated";
  const events = canReportEvents ? result?.events || [] : [];
  ui["event-filters"].hidden = !result || events.length === 0;
  ui["result-footnote"].hidden = !result || events.length === 0;
  ui["result-count"].textContent = result && canReportEvents ? String(events.length) : "—";
  ui["run-summary"].textContent = "";
  if (result) {
    const details = [];
    if (Number.isFinite(Number(result.processed_frames))) details.push(`${Number(result.processed_frames).toLocaleString("ru-RU")} кадров обработано`);
    if (result.duration_seconds != null) details.push(`Видео ${formatTime(result.duration_seconds)}`);
    if (Array.isArray(result.raw_events)) details.push(`Исходных эпизодов: ${result.raw_events.length}`);
    if (quality === "limited") details.push("Частично оценено");
    if (quality === "not_evaluated") details.push("Не оценено");
    ui["run-summary"].textContent = details.join(" · ");
  }
  for (const button of ui["event-filters"].querySelectorAll("button")) {
    const filter = button.dataset.filter;
    button.classList.toggle("active", filter === state.filter);
    button.setAttribute("aria-pressed", String(filter === state.filter));
    button.querySelector("span").textContent = String(filter === "all" ? events.length : events.filter((event) => event.status === filter).length);
  }
  const filtered = events.map((event, index) => ({ event, index })).filter(({ event }) => state.filter === "all" || event.status === state.filter);
  filtered.forEach(({ event, index }) => ui["event-grid"].append(createEventCard(event, index)));
  ui["results-empty"].hidden = filtered.length > 0;
  if (state.busy) {
    ui["results-empty-title"].textContent = "Анализируем видео";
    ui["results-empty-text"].textContent = "События появятся здесь после завершения обработки.";
  } else if (state.resultInvalid) {
    ui["results-empty-title"].textContent = "Результат анализа недоступен";
    ui["results-empty-text"].textContent = "Оценить наличие событий по этому ответу нельзя. Попробуйте запустить анализ заново.";
  } else if (result && quality === "not_evaluated") {
    ui["results-empty-title"].textContent = "Оценить остановки не удалось";
    ui["results-empty-text"].textContent = "Причины указаны выше. Выберите запись с неподвижной камерой и подходящим обзором. Это не результат «0 событий».";
  } else if (result && events.length === 0) {
    ui["results-empty-title"].textContent = quality === "limited" ? "На оценённой части события не найдены" : "События по выбранным условиям не найдены";
    ui["results-empty-text"].textContent = quality === "limited" ? "Исключённые интервалы не оценены. Проверьте их вручную; отсутствие событий на остальной части не гарантирует отсутствия нарушений." : "Проверьте зону и порог остановки. Отсутствие событий не гарантирует отсутствия нарушений.";
  } else if (result && filtered.length === 0) {
    ui["results-empty-title"].textContent = "В этой группе нет событий";
    ui["results-empty-text"].textContent = "Выберите другой фильтр, чтобы продолжить проверку.";
  } else if (state.jobStatus === "cancelled") {
    ui["results-empty-title"].textContent = "Анализ остановлен";
    ui["results-empty-text"].textContent = "Измените условия при необходимости и начните анализ заново.";
  } else if (state.jobStatus === "failed") {
    ui["results-empty-title"].textContent = "Результаты пока недоступны";
    ui["results-empty-text"].textContent = "Обработка не завершилась. Причина указана рядом с параметрами анализа.";
  } else {
    ui["results-empty-title"].textContent = "Здесь появятся найденные события";
    ui["results-empty-text"].textContent = "После анализа вы сможете открыть видеофрагмент и отметить результат проверки.";
  }
  refreshResultContext();
  renderResultWarnings();
  refreshShell();
}

async function updateEvent(id, status) {
  if (!state.resultJobId || state.eventUpdates.has(String(id)) || state.resultInvalid || resultQuality() === "not_evaluated") return;
  const jobId = state.resultJobId;
  const result = state.result;
  state.eventUpdates.add(String(id));
  renderResults();
  try {
    const response = await api(`/api/jobs/${encodeURIComponent(jobId)}/events/${encodeURIComponent(id)}`, jsonOptions("PATCH", { status }));
    if (state.resultJobId !== jobId || state.result !== result) return;
    const returned = response.event || response;
    if (!Object.hasOwn(statusLabels, returned.status)) throw new Error("Сервер не подтвердил изменение статуса. Попробуйте ещё раз.");
    const index = state.result.events.findIndex((event) => String(event.id) === String(id));
    if (index >= 0) state.result.events[index] = { ...state.result.events[index], ...returned };
  } catch (error) { showNotice(describeError(error)); }
  finally {
    state.eventUpdates.delete(String(id));
    renderResults();
  }
}

function openClip(event, index) {
  const url = safeURL(event.clip_url, true);
  if (!url) return;
  ui["clip-title"].textContent = `Событие ${String(index + 1).padStart(2, "0")} · запуск ${String(state.resultJobId || "").slice(0, 8)}`;
  ui["clip-details"].textContent = `Интервал события ${formatTime(event.start_seconds, true)} — ${formatTime(event.end_seconds, true)} · Наблюдалось стояние суммарно ${eventObservedText(event)}${eventTracks(event) ? ` · Треки ${eventTracks(event)}` : ""}${eventHasGaps(event) ? " · Есть разрывы наблюдения, не засчитанные как стояние" : ""}${event.observation_status === "uncertain" ? " · Конец остановки не подтверждён" : ""}`;
  ui["clip-segments"].replaceChildren();
  const details = segmentDetails(event, true);
  if (details) ui["clip-segments"].append(details);
  ui["clip-video"].src = url;
  ui["clip-link"].href = url;
  ui["clip-error"].hidden = true;
  ui["clip-dialog"].showModal();
  ui["clip-video"].play().catch(() => {});
}

ui["notice-close"].addEventListener("click", clearNotice);
ui["new-analysis"].addEventListener("click", newAnalysis);
ui["hero-upload"].addEventListener("click", () => {
  if (!state.busy && !state.loading) ui["video-upload"].click();
});
ui["hero-sample"].addEventListener("click", openExample);
ui["sidebar-sample"].addEventListener("click", openExample);
ui["nav-analysis"].addEventListener("click", () => navigateTo("analysis"));
ui["nav-events"].addEventListener("click", () => navigateTo("events"));
ui["sidebar-toggle"].addEventListener("click", () => setSidebar(!document.body.classList.contains("sidebar-open")));
ui["sidebar-close"].addEventListener("click", () => setSidebar(false));
ui["sidebar-backdrop"].addEventListener("click", () => setSidebar(false));
ui.sidebar.addEventListener("click", (event) => {
  if (event.target.closest("a[href]")) setSidebar(false, false);
});
document.addEventListener("keydown", (event) => {
  if (!document.body.classList.contains("sidebar-open")) return;
  if (event.key === "Escape") { event.preventDefault(); setSidebar(false); }
  if (event.key !== "Tab") return;
  const focusable = [...ui.sidebar.querySelectorAll('a[href], button:not(:disabled), [tabindex="0"]')]
    .filter((element) => !element.hidden && element.getClientRects().length > 0);
  if (!focusable.length) return;
  const first = focusable[0]; const last = focusable[focusable.length - 1];
  if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
  else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
});
mobileSidebar.addEventListener("change", () => setSidebar(false, false));
ui["sample-select"].addEventListener("change", updateSampleDescription);
ui["load-sample"].addEventListener("click", () => {
  const sample = selectedSample();
  if (sample) loadVideo(() => api("/api/videos/sample", jsonOptions("POST", { sample_id: sample.id })), sample);
});
ui["video-upload"].addEventListener("change", () => {
  const file = ui["video-upload"].files?.[0];
  if (!file) return;
  if (file.size === 0) { showNotice("Выбранный файл пуст. Выберите другую запись."); ui["video-upload"].value = ""; return; }
  const body = new FormData(); body.append("file", file);
  loadVideo(() => api("/api/videos", { method: "POST", body }));
});
ui["zone-overlay"].addEventListener("click", (event) => {
  const bounds = ui["zone-overlay"].getBoundingClientRect();
  state.showCursor = false;
  addPoint([(event.clientX - bounds.left) / bounds.width, (event.clientY - bounds.top) / bounds.height]);
});
ui["zone-overlay"].addEventListener("keydown", (event) => {
  if (state.polygonClosed || state.busy || state.loading) return;
  if (["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(event.key)) {
    event.preventDefault(); state.showCursor = true;
    const amount = event.shiftKey ? 0.1 : 0.01;
    const directions = { ArrowUp: [0, -amount], ArrowDown: [0, amount], ArrowLeft: [-amount, 0], ArrowRight: [amount, 0] };
    state.keyboardPoint = state.keyboardPoint.map((coordinate, index) => Math.max(0.01, Math.min(0.99, coordinate + directions[event.key][index])));
    drawZone();
  } else if (event.key === "Enter" || event.key === " ") { event.preventDefault(); state.showCursor = true; addPoint([...state.keyboardPoint]); }
  else if (event.code === "KeyC") { event.preventDefault(); closePolygon(); }
  else if (event.key === "Backspace" || event.key === "Delete") { event.preventDefault(); ui["undo-point"].click(); }
});
ui["zone-overlay"].addEventListener("blur", () => { state.showCursor = false; drawZone(); });
ui["undo-point"].addEventListener("click", () => {
  state.polygonClosed = false;
  state.polygon.pop();
  state.defaultZone = false;
  drawZone();
  saveSession();
});
ui["reset-zone"].addEventListener("click", () => { state.polygon = []; state.polygonClosed = false; state.defaultZone = false; drawZone(); saveSession(); });
ui["default-zone"].addEventListener("click", () => {
  const preset = state.video?.source?.default_polygon || state.video?.default_polygon || state.sample?.default_polygon;
  const validPreset = Array.isArray(preset) && preset.length >= 3 && preset.every((point) => Array.isArray(point) && point.length === 2 && point.every((value) => typeof value === "number" && value >= 0 && value <= 1));
  state.polygon = validPreset && polygonIsValid(preset) ? preset.map((point) => [...point]) : [[0.12, 0.36], [0.88, 0.36], [0.88, 0.88], [0.12, 0.88]];
  state.polygonClosed = true;
  state.defaultZone = true;
  clearNotice();
  drawZone();
  saveSession();
});
ui["close-zone"].addEventListener("click", closePolygon);
ui["tab-zone"].addEventListener("click", () => setMode("zone"));
ui["tab-result"].addEventListener("click", () => setMode("result"));
ui["detector-confidence"].addEventListener("input", () => { ui["confidence-output"].textContent = Number(ui["detector-confidence"].value).toLocaleString("ru-RU", { minimumFractionDigits: 2 }); });
for (const id of ["dwell-seconds", "sample-fps", "detector-confidence", "motion-threshold"]) {
  ui[id].addEventListener("change", saveSession);
  ui[id].addEventListener("input", updateControls);
}
ui["restore-result-settings"].addEventListener("click", () => {
  const context = state.resultContext;
  const config = context?.config;
  if (!config || state.busy || state.loading || context.videoId !== state.video?.video_id || !Array.isArray(config.polygon)) return;
  state.polygon = config.polygon.map((point) => [...point]);
  state.polygonClosed = polygonIsValid(state.polygon);
  state.defaultZone = false;
  for (const [key, id] of Object.entries(settingFields)) if (Number.isFinite(Number(config[key]))) ui[id].value = String(config[key]);
  ui["confidence-output"].textContent = Number(ui["detector-confidence"].value).toLocaleString("ru-RU", { minimumFractionDigits: 2 });
  setMode("zone");
  saveSession();
});
ui["start-analysis"].addEventListener("click", startAnalysis);
ui["cancel-analysis"].addEventListener("click", cancelAnalysis);
ui["retry-poll"].addEventListener("click", () => { state.pollErrors = 0; ui["retry-poll"].hidden = true; schedulePoll(0); });
ui["event-filters"].addEventListener("click", (event) => { const button = event.target.closest("button[data-filter]"); if (button) { state.filter = button.dataset.filter; renderResults(); } });
ui["close-dialog"].addEventListener("click", () => ui["clip-dialog"].close());
ui["clip-dialog"].addEventListener("close", () => clearMedia(ui["clip-video"]));
ui["clip-dialog"].addEventListener("click", (event) => { if (event.target === ui["clip-dialog"]) { const bounds = ui["clip-dialog"].getBoundingClientRect(); if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) ui["clip-dialog"].close(); } });
ui["clip-video"].addEventListener("error", () => { if (ui["clip-video"].getAttribute("src")) ui["clip-error"].hidden = false; });
ui["result-video"].addEventListener("error", () => { if (ui["result-video"].getAttribute("src")) showNotice("Не удалось воспроизвести обработанное видео. Карточки событий остаются доступны ниже."); });
new ResizeObserver(() => { if (state.video) drawZone(); }).observe(ui["video-stage"]);
window.addEventListener("pagehide", () => clearTimeout(state.pollTimer));

async function restoreSession(savedOverride) {
  let saved = savedOverride;
  if (!savedOverride) {
    try { saved = JSON.parse(localStorage.getItem(SESSION_KEY)); } catch { return; }
  }
  if (!saved?.video?.video_id) return;
  const video = saved.video;
  const preview = safeURL(video.preview_url, true);
  if (!preview || !(Number(video.width) > 0 && Number(video.height) > 0)) return;
  state.loading = true;
  updateControls();
  try {
    await loadPreview(preview);
    state.video = video;
    rememberJob(saved.jobId, video, "saved");
    state.sample = saved.sample || null;
    syncSampleToVideo();
    state.previewReady = true;
    const points = saved.polygon;
    state.polygon = Array.isArray(points) && points.length <= 20 && points.every((point) => Array.isArray(point) && point.length === 2 && point.every((value) => typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 1)) ? points : [];
    state.polygonClosed = !!saved.polygonClosed && polygonIsValid(state.polygon);
    state.defaultZone = !!saved.defaultZone;
    for (const [id, value] of Object.entries(saved.settings || {})) {
      if (["dwell-seconds", "sample-fps", "detector-confidence", "motion-threshold"].includes(id) && Number.isFinite(Number(value))) {
        const oldValue = ui[id].value; ui[id].value = value;
        if (!ui[id].checkValidity()) ui[id].value = oldValue;
      }
    }
    ui["confidence-output"].textContent = Number(ui["detector-confidence"].value).toLocaleString("ru-RU", { minimumFractionDigits: 2 });
    ui["video-stage"].style.aspectRatio = `${video.width} / ${video.height}`;
    ui["source-info"].hidden = false;
    ui["video-name"].textContent = video.name || "Выбранное видео";
    ui["video-metadata"].textContent = `${video.width} × ${video.height} · ${formatTime(video.duration_seconds)}`;
    renderPreviewInfo(video);
    ui["source-badge"].textContent = state.sample ? "УЧЕБНЫЙ ПРИМЕР" : "ВАША ЗАПИСЬ";
    ui["sample-note"].hidden = !state.sample;
    sourceAttribution(video.source || state.sample);
    setMode("zone");
    if (typeof saved.jobId === "string" && /^[a-f0-9]{32}$/.test(saved.jobId)) {
      state.jobId = saved.jobId;
      state.busy = true;
      showProgress("queued", 0, savedOverride ? "Открываем сохранённый запуск. Повторная обработка не запускается." : "Восстанавливаем последнее задание…");
      schedulePoll(0);
    }
  } catch {
    showNotice(savedOverride ? "Сохранённый запуск найден, но его исходное видео недоступно. Проверьте файлы этого запуска." : "Предыдущее видео больше недоступно. Выберите запись заново.");
    if (!savedOverride) { try { localStorage.removeItem(SESSION_KEY); } catch { /* Optional storage. */ } }
  } finally {
    state.loading = false;
    updateControls();
    if (savedOverride && state.video) saveSession();
  }
}

async function restoreInitialSession() {
  const query = new URLSearchParams(window.location.search);
  if (!query.has("job")) return restoreSession();
  const values = query.getAll("job");
  if (values.length !== 1 || !/^[a-f0-9]{32}$/i.test(values[0])) {
    showNotice("Ссылка на сохранённый запуск повреждена. Откройте её заново из отчёта или выберите видео для нового анализа.");
    return;
  }
  const jobId = values[0].toLowerCase();
  state.loading = true;
  updateControls();
  try {
    const job = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
    if (typeof job.video_id !== "string" || !/^[a-f0-9]{32}$/.test(job.video_id)) throw new Error("В сохранённом запуске не указан исходный видеофайл.");
    const metadata = await api(`/uploads/${encodeURIComponent(job.video_id)}/metadata.json`);
    // The static metadata also has a local filesystem path; keep only UI fields.
    const fields = ["video_id", "name", "width", "height", "duration_seconds", "fps", "preview_url", "video_url", "source", "preview_seconds", "preview_frame_index", "preview_warning", "source_sha256"];
    const video = Object.fromEntries(fields.filter((key) => Object.hasOwn(metadata, key)).map((key) => [key, metadata[key]]));
    if (video.video_id !== job.video_id || !safeURL(video.preview_url, true) || !(Number(video.width) > 0 && Number(video.height) > 0)) throw new Error("Данные исходного видео этого запуска неполные. Проверьте сохранённые файлы.");
    const config = job.result?.config || job.config || {};
    await restoreSession({
      video, sample: video.source?.id ? video.source : null, jobId,
      polygon: config.polygon || [], polygonClosed: Array.isArray(config.polygon) && polygonIsValid(config.polygon), defaultZone: false,
      settings: Object.fromEntries(Object.entries(settingFields).filter(([key]) => Number.isFinite(Number(config[key]))).map(([key, id]) => [id, String(config[key])])),
    });
  } catch (error) {
    showNotice(error.status === 404 ? "Сохранённый запуск или его исходное видео не найдены. Проверьте ссылку и файлы отчёта." : describeError(error));
  } finally {
    state.loading = false;
    updateControls();
  }
}

async function revealAvailableReports() {
  // Generated research pages are optional and intentionally absent from fresh clones.
  // Probe locally before offering a link; no video or inference job is started.
  const links = Array.from(document.querySelectorAll("a[data-local-report]"));
  const paths = [...new Set(links.map((link) => link.getAttribute("href")))];
  await Promise.allSettled(paths.map(async (path) => {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 5000);
    try {
      const response = await fetch(path, { method: "HEAD", cache: "no-store", signal: controller.signal });
      if (!response.ok || !response.headers.get("content-type")?.includes("text/html")) return;
      for (const link of links) {
        if (link.getAttribute("href") === path) link.hidden = false;
      }
    } catch { /* An unavailable optional report must not interrupt the application. */ }
    finally { clearTimeout(timeout); }
  }));
}

renderRecentJobs();
setSidebar(false, false);
updateControls();
Promise.allSettled([loadSamples(), restoreInitialSession(), revealAvailableReports()]);
