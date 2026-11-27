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

function message(id, text = "") {
  el(id).textContent = text;
  el(id).hidden = !text;
}

function clearPreview() {
  const player = el("player");
  if (player.hasAttribute("src")) {
    player.pause();
    player.removeAttribute("src");
    player.load();
  }
  player.hidden = true;
}

function editSource() {
  clearPreview();
  const file = state?.items.find(item => item.id === el("source").value);
  if (!file) return;
  const values = settings.get(file.id);
  const tracks = file.audio.map((track, n) => {
    const tags = track.tags || {};
    const label = ["音轨 " + (n + 1), tags.title, tags.language, track.codec_name.toUpperCase(),
      track.channels && track.channels + " 声道"].filter(Boolean).join(" · ");
    return new Option(label, track.index);
  });
  el("track").replaceChildren(...tracks);
  if (!tracks.length) el("track").add(new Option("文件无音轨", ""));
  else el("track").value = values.track;
  el("start").value = values.start;
  el("end").value = values.end;
}

function controls() {
  const locked = Boolean(busy || !state?.engine.ready || state.running || state.loading);
  el("settings").disabled = locked;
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
  const audioOnly = ["mp3", "wav", "m4a", "flac"].includes(el("format").value);
  const hints = {
    convert: audioOnly ? "导出默认音轨，兼容时直接复制。" : "导出主视频和全部音轨。符合目标格式的轨道直接复制。",
    compress: "导出 MP4。填写目标大小后使用两遍编码，实际大小随内容略有变化。",
    extract: "可为每个文件分别选择音轨。「保留原编码」直接复制所选音轨。",
    clip: el("cut").value === "fast" ? "快速导出 MKV（纯音频为 MKA）。起点可能提前到上一个关键帧。"
      : "精确导出 MP4（纯音频为 M4A）。预览从所选起点开始，最长 8 秒。"
  };
  el("hint").textContent = hints[mode];
}

function showMode() {
  mode = page.querySelector("input[name=media-mode]:checked").value;
  const choices = formats[mode] || [];
  el("format").replaceChildren(...choices.map(f => new Option(f === "copy" ? "保留原编码" : f.toUpperCase(), f)));
  el("format-label").hidden = !choices.length;
  el("height-label").hidden = el("size-label").hidden = mode !== "compress";
  el("cut-label").hidden = el("start-label").hidden = el("end-label").hidden = el("preview").hidden = mode !== "clip";
  el("track-label").hidden = mode !== "extract";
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
  name.title = file.path;
  const meta = document.createElement("small");
  const video = file.video;
  meta.textContent = [video && (video.width + " × " + video.height + " " + video.codec_name.toUpperCase()),
    file.audio.length + " 条音轨", file.duration && file.duration.toFixed(2) + " 秒", formatBytes(file.size)].filter(Boolean).join(" · ");
  const detail = document.createElement("small");
  const progress = document.createElement("progress");
  progress.max = 100;
  progress.setAttribute("aria-label", file.name + " 导出进度");
  info.append(name, meta, detail, progress);
  row.append(info);
  for (const [action, label] of [["open", "打开目录"], ["remove", "移除"]]) {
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
    row.querySelector("small:last-of-type").textContent = [status, file.detail, file.output].filter(Boolean).join(" · ");
    row.querySelector("[data-action=open]").hidden = !file.output;
  }
  for (const [key, row] of rows) {
    row.remove();
    settings.delete(key);
  }
  const source = el("source");
  if (files.length !== source.options.length || files.some((file, i) => file.id !== source.options[i].value)) {
    const previous = source.value;
    source.replaceChildren(...files.map(file => new Option(file.name, file.id)));
    if (settings.has(previous)) source.value = previous;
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
  api = window.pywebview.api.media;
  el("download").onclick = () => act("正在处理下载…", () =>
    downloadingFFmpeg(state.engine.stage) ? api.pause_download() : api.download_engine());
  el("modes").onchange = showMode;
  el("format").onchange = el("cut").onchange = hints;
  el("source").onchange = editSource;
  el("track").onchange = () => { settings.get(el("source").value).track = Number(el("track").value); };
  for (const field of ["start", "end"]) {
    el(field).oninput = () => {
      settings.get(el("source").value)[field] = el(field).value;
      clearPreview();
    };
  }
  el("files").onclick = () => act("正在选择和读取文件…", () => api.choose_files());
  el("choose").onclick = () => act("正在选择目录…", () => api.choose_folder());
  el("list").onclick = event => {
    const button = event.target.closest("button");
    if (!button) return;
    const id = button.closest("li").dataset.id;
    act("正在处理…", () => button.dataset.action === "remove" ? api.remove(id) : api.open_output(id));
  };
  el("preview").onclick = () => act("正在生成预览…", async () => {
    const id = el("source").value;
    const url = await api.preview(id, settings.get(id));
    if (page.hidden || id !== el("source").value) return;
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
    await api.start({ mode, format: el("format").value, height: Number(el("height").value),
      size: size === "" ? null : Number(size), cut: el("cut").value }, Object.fromEntries(settings));
  });
  el("stop").onclick = () => act("正在取消…", () => api.cancel());
  const drop = el("drop");
  for (const type of ["dragover", "drop"]) {
    window.addEventListener(type, event => { if (!page.hidden) event.preventDefault(); });
  }
  drop.ondragover = event => {
    event.preventDefault();
    event.dataTransfer.dropEffect = el("files").disabled ? "none" : "copy";
    drop.classList.toggle("dragging", !el("files").disabled);
  };
  drop.ondragleave = event => { if (!drop.contains(event.relatedTarget)) drop.classList.remove("dragging"); };
  drop.ondrop = () => drop.classList.remove("dragging");
  new MutationObserver(() => {
    if (page.hidden) {
      clearTimeout(timer);
      clearPreview();
    } else refresh();
  }).observe(page, { attributes: true, attributeFilter: ["hidden"] });
  showMode();
  controls();
  refresh();
}

if (window.pywebview?.api) initialize();
else window.addEventListener("pywebviewready", initialize, { once: true });
