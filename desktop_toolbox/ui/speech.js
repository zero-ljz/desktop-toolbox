import { BrowserRecorder, canRecord } from "./recorder.js";
import { copyText, inBrowser, toolbox, whenReady } from "./runtime.js";
import { bindFileImport } from "./file-import.js";
import { downloadStages, renderModelCard } from "./model-card.js";
import { downloadingFFmpeg, renderFFmpegCard } from "./ffmpeg-card.js";

const el = id => document.getElementById("speech-" + id);
const card = document.querySelector("#speech .model-card");
const page = document.getElementById("speech");
const jobStages = ["resolving", "fetching", "opening", "recording", "finishing", "decoding", "loading", "transcribing", "stopping"];
const segments = [];
let api, config, picker, state, timer;
let pending = false, recorder, recordingLanguage, recordedFile;

function clock(seconds) {
  const pad = n => String(n).padStart(2, "0");
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60].map(pad).join(":");
}

function errorMessage(text = "") {
  el("error").textContent = text;
  el("error").hidden = !text;
}

function renderControls() {
  const recording = Boolean(recorder) || (!inBrowser && state.stage === "recording");
  const busy = recording || jobStages.includes(state.stage);
  const available = state.ready && state.engine.ready && !pending && !busy;
  renderFFmpegCard(el("engine"), state.engine, pending);
  el("file").disabled = !available;
  el("awake").disabled = !available;
  el("link").disabled = !available;
  el("link-text").disabled = !available;
  el("link-start").disabled = !available;
  el("lang").disabled = !available;
  el("mic").disabled = (inBrowser && !canRecord()) || (recording ? pending : !available);
  el("mic-label").textContent = recording ? "结束录音并转写" : recordedFile ? "重试转写录音" : "开始录音";
  el("saved-recording").hidden = !recordedFile || pending;
  el("stop").hidden = !busy;
  el("stop").disabled = pending || state.stage === "stopping";
  el("stop").textContent = recording ? "取消录音" : "停止转写";
  el("download").disabled = pending || ["checking", "verifying"].includes(state.stage);
  for (const id of ["copy", "txt", "srt"]) el(id).disabled = pending || busy || !segments.length;
  document.querySelector('.sidebar-item[aria-controls="speech"]')?.classList.toggle("is-recording", recording);
}

function render(snapshot) {
  if (state && snapshot.revision < state.revision) return;
  if (!state || state.session !== snapshot.session) {
    segments.length = 0;
    el("segments").replaceChildren();
  }
  state = snapshot;
  const scroll = el("scroll");
  const atEnd = scroll.scrollTop + scroll.clientHeight >= scroll.scrollHeight - 16;
  const fragment = document.createDocumentFragment();
  // A poll and a button response may carry overlapping slices of the same session.
  for (const segment of snapshot.segments.slice(segments.length - snapshot.offset)) {
    segments.push(segment);
    const row = document.createElement("li");
    const time = document.createElement("time");
    time.dateTime = "PT" + segment.start / 1000 + "S";
    time.textContent = clock(Math.floor(segment.start / 1000));
    const text = document.createElement("span");
    text.dir = "auto";
    text.textContent = segment.text;
    row.append(time, text);
    fragment.append(row);
  }
  el("segments").append(fragment);
  el("placeholder").hidden = segments.length > 0;
  el("placeholder").textContent = state.stage === "done" ? "未识别到语音。请确认音频中有清晰的人声。" :
    jobStages.includes(state.stage) && state.stage !== "stopping" ? "正在等待转写结果…" : "转写结果将在这里显示。";
  if (atEnd) scroll.scrollTop = scroll.scrollHeight;
  const labels = {
    resolving: "正在解析视频链接…",
    fetching: state.percent == null ? "正在下载音轨…" : `正在下载音轨 · ${state.percent}%`,
    opening: "正在打开音频…", recording: "正在录音 · " + clock(state.seconds || 0),
    finishing: "正在结束录音…", decoding: "正在读取音轨…", loading: "正在加载语音模型…",
    transcribing: segments.length ? `正在转写 · 已识别 ${segments.length} 段` : "正在转写…",
    stopping: "正在停止…",
    cancelled: segments.length ? `已停止 · 保留 ${segments.length} 段` : "已停止",
    done: `已完成 · ${segments.length} 段 · 用时 ${state.elapsed} 秒`
  };
  el("status").textContent = recorder ? "正在使用此设备的麦克风 · " + clock(Math.floor((Date.now() - recorder.since) / 1000)) : labels[state.stage] || "";
  el("name").textContent = state.name || "";
  errorMessage(state.error);
  renderModelCard(card, state, config.size);
  renderControls();
  clearTimeout(timer);
  if (recorder || downloadStages.includes(state.stage) || jobStages.includes(state.stage)) {
    timer = setTimeout(poll, 250);
  } else if (!page.hidden) {
    timer = setTimeout(poll, state.engine.ready ? 1800 : 650);
  }
}

async function refresh() {
  render(await api.status(state?.session ?? null, segments.length));
}

async function poll() {
  try {
    await refresh();
  } catch {
    errorMessage("暂时无法连接桌面应用，正在重试。");
    timer = setTimeout(poll, 1500);
  }
}

async function invoke(action) {
  if (pending) return;
  pending = true;
  renderControls();
  try {
    const notice = await action();
    await refresh();
    if (typeof notice === "string") el("status").textContent = notice;
  } catch (error) {
    errorMessage(error.message || String(error));
  } finally {
    pending = false;
    renderControls();
  }
}

async function initialize() {
  api = toolbox().speech;
  config = await api.configuration();
  picker = DesktopUIKit.createSelect({
    id: "speech-lang", value: "auto", options: config.languages.map(([value, label]) => ({ value, label }))
  });
  el("picker").append(picker);
  el("lang").setAttribute("aria-label", "语音语言");
  await refresh();
  new MutationObserver(() => { if (!page.hidden) poll(); })
    .observe(page, { attributes: true, attributeFilter: ["hidden"] });
  el("engine-download").onclick = () => invoke(() =>
    downloadingFFmpeg(state.engine.stage) ? api.pause_download() : api.download_engine());
  el("download").onclick = () => invoke(() => downloadStages.includes(state.stage) ? api.cancel(state.taskId) : api.download());
  el("file").onclick = () => invoke(() => api.open_file(picker.getValue(), el("awake").checked));
  const form = el("link-form");
  const input = el("link-text");
  function showLinkForm(show) {
    form.hidden = !show;
    el("link").setAttribute("aria-expanded", String(show));
    if (show) input.focus();
  }
  function importLink(text) {
    return invoke(async () => {
      await api.import_link(text, picker.getValue(), el("awake").checked);
      showLinkForm(false);
      input.value = "";
    });
  }
  el("link").onclick = () => showLinkForm(form.hidden);
  form.onsubmit = event => {
    event.preventDefault();
    importLink(input.value);
  };
  bindFileImport(page, el("file"), paths => invoke(() => api.import_files(paths, picker.getValue(), el("awake").checked)), importLink);
  if (inBrowser) {
    function discardRecording() {
      const link = el("save-recording");
      if (link.hasAttribute("href")) URL.revokeObjectURL(link.href);
      link.removeAttribute("href");
      recordedFile = null;
    }
    el("discard-recording").onclick = () => {
      discardRecording();
      errorMessage();
      renderControls();
    };
    el("mic-note").hidden = canRecord();
    el("mic").onclick = () => invoke(async () => {
      if (recorder) {
        const current = recorder;
        recorder = null;
        recordedFile = await current.stop(true);
        const link = el("save-recording");
        link.href = URL.createObjectURL(recordedFile);
        link.download = recordedFile.name;
      }
      if (recordedFile) {
        await api.import_files([recordedFile], recordingLanguage, el("awake").checked);
        discardRecording();
      } else {
        const current = new BrowserRecorder();
        await current.start();
        recordingLanguage = picker.getValue();
        recorder = current;
      }
    });
    window.addEventListener("pagehide", () => recorder?.release());
  } else {
    el("mic").onclick = () => invoke(() => state.stage === "recording" ? api.finish_recording() : api.record(picker.getValue(), el("awake").checked));
  }
  el("stop").onclick = () => invoke(async () => {
    if (recorder) {
      const current = recorder;
      recorder = null;
      await current.stop(false);
    } else await api.cancel(state.taskId);
  });
  el("copy").onclick = () => invoke(async () => {
    await copyText(segments.map(segment => segment.text).join("\n"));
    return "已复制全文";
  });
  for (const kind of ["txt", "srt"]) {
    el(kind).onclick = () => invoke(async () => {
      if (await api.export(kind, state.session)) return "已导出 " + kind.toUpperCase();
    });
  }
}

function start() {
  initialize().catch(error => errorMessage("语音工具初始化失败。" + (error.message || error)));
}
whenReady(start);
