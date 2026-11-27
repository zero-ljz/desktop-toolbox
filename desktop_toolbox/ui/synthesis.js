import { inBrowser, resultUrl, toolbox, whenReady } from "./runtime.js";
import { downloadStages, renderModelCard } from "./model-card.js";

const el = id => document.getElementById("synthesis-" + id);
const card = document.querySelector("#synthesis .model-card");
const running = stage => ["loading", "synthesizing"].includes(stage);
let api, config, voice, language, state, timer, audioUrl;
let pending = false, audioVersion = 0;

function message(value = "") {
  el("error").textContent = value;
  el("error").hidden = !value;
}

function controls() {
  const busy = running(state.stage);
  el("run").disabled = pending || !state.ready || busy || !el("text").value.trim();
  el("stop").hidden = !busy;
  el("stop").disabled = pending;
  el("export").disabled = pending || audioVersion !== state.version;
  el("download").disabled = !config.supported || pending || ["checking", "verifying"].includes(state.stage);
}

async function loadAudio(version, size) {
  if (inBrowser) {
    el("player").src = resultUrl("synthesis", version);
    el("result").hidden = false;
    audioVersion = version;
    return;
  }
  const chunks = [];
  for (let offset = 0; offset < size;) {
    const encoded = await api.audio_chunk(version, offset);
    const bytes = Uint8Array.from(atob(encoded), c => c.charCodeAt(0));
    if (!bytes.length) throw new Error("无法读取合成音频。");
    chunks.push(bytes);
    offset += bytes.length;
  }
  const previous = audioUrl;
  audioUrl = URL.createObjectURL(new Blob(chunks, { type: "audio/wav" }));
  el("player").src = audioUrl;
  el("result").hidden = false;
  audioVersion = version;
  if (previous) URL.revokeObjectURL(previous);
}

async function refresh() {
  clearTimeout(timer);
  const next = await api.status();
  if (state && next.revision < state.revision) return;
  state = next;
  renderModelCard(card, state, config.size, config.backend);
  if (!config.supported) card.querySelector(".model-caption [role=status]").textContent = "当前系统暂不支持";
  const labels = {
    loading: "正在准备语音引擎…", synthesizing: "正在合成…", cancelled: "已停止合成",
    done: `音频 ${state.duration} 秒 · 合成耗时 ${state.elapsed} 秒`
  };
  el("status").textContent = labels[state.stage] || "";
  message(state.error);
  if (state.version && state.version !== audioVersion) await loadAudio(state.version, state.audioSize);
  controls();
  if (running(state.stage) || downloadStages.includes(state.stage)) timer = setTimeout(poll, 350);
  else if (!document.getElementById("synthesis").hidden && !document.hidden) timer = setTimeout(poll, 1800);
}

async function poll() {
  try {
    await refresh();
  } catch (error) {
    message(error.message || "无法读取语音合成状态，正在重试。");
    timer = setTimeout(poll, 1500);
  }
}

async function invoke(action) {
  if (pending) return;
  clearTimeout(timer);
  pending = true;
  controls();
  try {
    const notice = await action();
    await refresh();
    if (typeof notice === "string") el("status").textContent = notice;
  } catch (error) {
    message(error.message || String(error));
    if (running(state.stage) || downloadStages.includes(state.stage)) timer = setTimeout(poll, 1000);
  } finally {
    pending = false;
    controls();
  }
}

async function initialize() {
  api = toolbox().synthesis;
  config = await api.configuration();
  function picker(id, items) {
    const select = DesktopUIKit.createSelect({ id: "synthesis-" + id,
      options: items.map(([value, label]) => ({ value, label })) });
    el(id + "-picker").append(select);
    return select;
  }
  voice = picker("voice", config.speakers);
  language = picker("language", config.languages);
  el("text").maxLength = config.maxChars;
  el("instruction").maxLength = config.maxInstruction;
  await refresh();
  const page = document.getElementById("synthesis");
  const visible = () => { if (!page.hidden && !document.hidden) poll(); };
  new MutationObserver(visible).observe(page, { attributes: true, attributeFilter: ["hidden"] });
  document.addEventListener("visibilitychange", visible);
  el("text").oninput = controls;
  el("run").onclick = () => invoke(() => api.synthesize(el("text").value, voice.getValue(),
    language.getValue(), el("instruction").value));
  el("stop").onclick = () => invoke(() => api.cancel(state.taskId));
  el("download").onclick = () => invoke(() => downloadStages.includes(state.stage) ? api.cancel(state.taskId) : api.download());
  el("export").onclick = () => invoke(async () => {
    if (await api.export(audioVersion)) return "已导出 WAV";
  });
}

function start() {
  initialize().catch(error => message("语音合成初始化失败。" + (error.message || error)));
}
whenReady(start);
