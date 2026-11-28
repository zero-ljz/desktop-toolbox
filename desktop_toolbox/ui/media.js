import { inBrowser, toolbox, whenReady } from "./runtime.js";
import { bindFileImport } from "./file-import.js";
import { formatBytes } from "./transfer-client/format.js";
import { downloadingFFmpeg, renderFFmpegCard } from "./ffmpeg-card.js";

const page = document.getElementById("media");
const el = id => document.getElementById("media-" + id);
const formats = {
  convert: ["mp4", "mkv", "mp3", "wav", "m4a", "flac"],
  extract: ["copy", "mp3", "wav", "m4a", "flac"]
};
const runLabels = { convert: "开始转换", compress: "开始压缩", extract: "提取音轨", clip: "导出片段" };
const states = { ready: "待处理", queued: "排队中", active: "处理中", done: "已完成", cancelled: "已取消", failed: "失败" };
const settings = new Map();
let api, state, timer, generation = 0, busy = "", mode = "convert";

function picker(id, config) {
  const select = DesktopUIKit.createSelect({ id: "media-" + id, ...config });
  el(id + "-field").append(select);
  return select;
}

const formatPicker = picker("format", { onChange: hints });
const heightPicker = picker("height", {
  options: [0, 2160, 1080, 720, 480].map(value => ({ value, label: value ? "最高 " + value + "p" : "保持原高度" })),
  value: 1080
});
const cutPicker = picker("cut", {
  options: [{ value: "exact", label: "精确截取 · 转码" }, { value: "fast", label: "关键帧截取 · 直接复制" }],
  onChange: hints
});
const sourcePicker = picker("source", { onChange: editSource });
const trackPicker = picker("track", {
  onChange: value => { settings.get(sourcePicker.getValue()).track = value; }
});
DesktopUIKit.bindNumberStepper(el("size"));
const startStepper = DesktopUIKit.bindNumberStepper(el("start"));
const endStepper = DesktopUIKit.bindNumberStepper(el("end"));

function message(id, text = "") {
  el(id).textContent = text;
  el(id).hidden = !text;
}

function clearPreview() {
  const player = el("player");
  if (player.hasAttribute("src")) {
    player.pause();
    if (player.src.startsWith("blob:")) URL.revokeObjectURL(player.src);
    player.removeAttribute("src");
    player.load();
  }
  player.hidden = true;
}

function editSource() {
  clearPreview();
  const file = state?.items.find(item => item.id === sourcePicker.getValue());
  if (!file) return;
  const values = settings.get(file.id);
  const tracks = file.audio.map((track, n) => {
    const tags = track.tags || {};
    const label = ["音轨 " + (n + 1), tags.title, tags.language, track.codec_name.toUpperCase(),
      track.channels && track.channels + " 声道"].filter(Boolean).join(" · ");
    return { label, value: track.index };
  });
  trackPicker.setOptions(tracks.length ? tracks : [{ label: "文件无音轨", value: null }], values.track);
  trackPicker.trigger.disabled = !tracks.length;
  el("start").value = values.start;
  el("end").value = values.end;
  startStepper.refresh();
  endStepper.refresh();
}

function controls() {
  const locked = Boolean(busy || !state?.engine.ready || state.running || state.loading);
  el("settings").disabled = locked;
  if (locked) page.querySelector(".custom-select.open")?.close();
  el("files").disabled = locked;
  el("modes").disabled = locked;
  el("run").disabled = locked || !state?.items.length;
  el("stop").hidden = !state?.running;
  el("stop").disabled = Boolean(busy);
  if (state) renderFFmpegCard(el("engine"), state.engine, busy);
  for (const button of el("list").querySelectorAll("[data-action=remove]")) button.disabled = locked;
  const done = state?.items.filter(i => i.state === "done").length || 0;
  const failed = state?.items.filter(i => i.state === "failed").length || 0;
  const cancelled = state?.items.filter(i => i.state === "cancelled").length || 0;
  const results = [done && ("已完成 " + done), failed && ("失败 " + failed), cancelled && ("已取消 " + cancelled)];
  el("status").textContent = busy || (state?.loading ? "正在读取媒体信息…" : state?.running ? "正在处理队列…" : results.filter(Boolean).join(" · "));
}

function hints() {
  const audioOnly = ["mp3", "wav", "m4a", "flac"].includes(formatPicker.getValue());
  const hints = {
    convert: audioOnly ? "导出默认音轨，兼容时直接复制。" : "导出主视频和全部音轨。符合目标格式的轨道直接复制。",
    compress: "导出 MP4。填写目标大小后使用两遍编码，实际大小随内容略有变化。",
    extract: "可为每个文件分别选择音轨。「保留原编码」直接复制所选音轨。",
    clip: cutPicker.getValue() === "fast" ? "快速导出 MKV（纯音频为 MKA）。起点可能提前到上一个关键帧。"
      : "精确导出 MP4（纯音频为 M4A）。预览从所选起点开始，最长 8 秒。"
  };
  el("hint").textContent = hints[mode];
}

function showMode() {
  mode = page.querySelector("input[name=media-mode]:checked").value;
  const choices = formats[mode] || [];
  formatPicker.setOptions(choices.map(value => ({ value, label: value === "copy" ? "保留原编码" : value.toUpperCase() })));
  el("format-field").hidden = !choices.length;
  el("height-field").hidden = el("size-label").hidden = mode !== "compress";
  el("cut-field").hidden = el("start-label").hidden = el("end-label").hidden = el("preview").hidden = mode !== "clip";
  el("track-field").hidden = mode !== "extract";
  el("editor").hidden = !state?.items.length || !["clip", "extract"].includes(mode);
  el("run").textContent = runLabels[mode];
  editSource();
  hints();
}

function addRow(file) {
  const row = document.createElement("li");
  row.dataset.id = file.id;
  const info = document.createElement("div");
  const name = document.createElement("strong");
  name.textContent = file.name;
  name.title = inBrowser ? file.name : file.path;
  const meta = document.createElement("small");
  const video = file.video;
  meta.textContent = [video && (video.width + " × " + video.height + " " + video.codec_name.toUpperCase()),
    file.audio.length + " 条音轨", file.duration && file.duration.toFixed(2) + " 秒", formatBytes(file.size)].filter(Boolean).join(" · ");
  const detail = document.createElement("small");
  const progress = document.createElement("progress");
  progress.className = "progress-bar";
  progress.max = 100;
  progress.setAttribute("aria-label", file.name + " 导出进度");
  info.append(name, meta, detail, progress);
  row.append(info);
  for (const [action, label] of [["open", inBrowser ? "下载结果" : "打开目录"], ["remove", "移除"]]) {
    const button = document.createElement("button");
    button.className = "quiet";
    button.type = "button";
    button.dataset.action = action;
    button.textContent = label;
    row.append(button);
  }
  return row;
}

function render(next) {
  const previousFiles = state?.items || [];
  state = next;
  const files = state.items;
  const rows = new Map([...el("list").children].map(row => [row.dataset.id, row]));
  for (const file of files) {
    if (!settings.has(file.id)) {
      const track = file.audio.find(t => t.disposition.default) || file.audio[0];
      settings.set(file.id, { track: track?.index ?? null, start: 0, end: file.duration || "" });
    }
    const row = rows.get(file.id) || el("list").appendChild(addRow(file));
    rows.delete(file.id);
    row.dataset.state = file.state;
    const progress = row.querySelector("progress");
    progress.hidden = file.state !== "active";
    progress.value = file.progress;
    const status = file.state === "active" ? states.active + " " + file.progress + "%" : states[file.state];
    row.querySelector("small:last-of-type").textContent = [status, file.detail, inBrowser ? "" : file.output].filter(Boolean).join(" · ");
    row.querySelector("[data-action=open]").hidden = !file.output;
  }
  for (const [key, row] of rows) {
    row.remove();
    settings.delete(key);
  }
  if (files.length !== previousFiles.length || files.some((file, i) => file.id !== previousFiles[i].id)) {
    const previous = sourcePicker.getValue();
    const options = files.map(file => ({ value: file.id, label: file.name }));
    sourcePicker.setOptions(options, settings.has(previous) ? previous : undefined);
    editSource();
  }
  el("editor").hidden = !files.length || !["extract", "clip"].includes(mode);
  el("folder").textContent = state.folder || "各源文件所在目录";
  el("count").textContent = files.length + " 个文件";
  message("notice", state.notice);
  controls();
}

async function refresh() {
  clearTimeout(timer);
  if (!api || page.hidden || busy) return;
  const request = ++generation;
  try {
    const next = await api.status();
    if (request === generation) render(next);
  } catch (error) {
    if (request === generation) message("error", error.message || String(error));
  } finally {
    if (request === generation && !page.hidden) timer = setTimeout(refresh, 650);
  }
}

async function act(label, action) {
  if (busy) return;
  busy = label;
  ++generation;
  clearTimeout(timer);
  message("error");
  controls();
  try {
    await action();
  } catch (error) {
    message("error", error.message || String(error));
  } finally {
    busy = "";
    controls();
    await refresh();
  }
}

function initialize() {
  api = toolbox().media;
  el("download").onclick = () => act("正在处理下载…", () =>
    downloadingFFmpeg(state.engine.stage) ? api.pause_download() : api.download_engine());
  el("modes").onchange = showMode;
  for (const field of ["start", "end"]) {
    el(field).oninput = () => {
      settings.get(sourcePicker.getValue())[field] = el(field).value;
      clearPreview();
    };
  }
  el("files").onclick = () => act("正在选择和读取文件…", () => api.choose_files());
  el("choose").onclick = () => act("正在选择目录…", () => api.choose_folder());
  el("list").onclick = event => {
    const button = event.target.closest("button");
    if (!button) return;
    const id = button.closest("li").dataset.id;
    act("正在处理…", () => {
      if (button.dataset.action === "remove") return api.remove(id);
      return inBrowser ? api.open_output(id, state.taskId) : api.open_output(id);
    });
  };
  el("preview").onclick = () => act("正在生成预览…", async () => {
    const id = sourcePicker.getValue();
    const url = await api.preview(id, settings.get(id));
    if (page.hidden || id !== sourcePicker.getValue()) {
      if (inBrowser) URL.revokeObjectURL(url);
      return;
    }
    clearPreview();
    const player = el("player");
    player.src = url;
    player.hidden = false;
    player.play().catch(error => {
      if (!player.hidden && !["AbortError", "NotAllowedError"].includes(error.name)) {
        message("error", "无法播放片段预览。");
      }
    });
  });
  el("run").onclick = () => act("正在提交…", async () => {
    clearPreview();
    const size = el("size").value;
    await api.start({ mode, keepAwake: el("awake").checked, format: formatPicker.getValue(), height: heightPicker.getValue(),
      size: size === "" ? null : Number(size), cut: cutPicker.getValue() }, Object.fromEntries(settings));
  });
  el("stop").onclick = () => act("正在取消…", () => api.cancel(state.taskId));
  bindFileImport(page, el("files"), paths => act("正在读取文件…", () => api.import_files(paths)));
  new MutationObserver(() => {
    if (page.hidden) {
      clearTimeout(timer);
      page.querySelector(".custom-select.open")?.close();
      clearPreview();
    } else refresh();
  }).observe(page, { attributes: true, attributeFilter: ["hidden"] });
  showMode();
  controls();
  refresh();
}

whenReady(initialize);
