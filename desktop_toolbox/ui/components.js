import { toolbox, whenReady } from "./runtime.js";
import { bytes } from "./format-size.js";
import { downloadStages } from "./model-card.js";
import { bindComponentFiles, platformLabel } from "./component-files.js";

const catalog = {
  translation: ["Hy-MT2 1.8B", "AI 翻译", "translate"],
  speech: ["Whisper small", "语音转文字", "mic"],
  synthesis: ["Qwen3-TTS 1.7B", "语音合成", "speaker-2"],
  ocr: ["RapidOCR", "图片文字识别", "scan-text"],
  removal: ["RTMDet-Ins 与 LaMa", "图片物体消除", "eraser"],
  ffmpeg: ["FFmpeg", "语音转文字、音视频转换器、网站音视频下载", "video-clip"]
};
const el = id => document.getElementById(id);
const rows = new Map(), pending = new Set();
const dialog = el("component-dialog"), page = el("settings");
let api, timer, revision = 0, selected;

function status(item) {
  if (item.error) return item.error;
  if (item.stage === "connecting") return "正在连接下载源…";
  if (item.stage === "downloading") return "正在下载 " + bytes(item.received) + " / " + bytes(item.size);
  if (["checking", "verifying"].includes(item.stage)) return "正在校验…";
  if (item.ready) return item.inUse ? "使用中" : "已就绪";
  if (item.id === "ffmpeg" && item.missing.length === 1) return "缺少 " + item.missing[0];
  if (item.received || item.stage === "paused") return "已暂停 · 还需下载 " + bytes(item.size - item.received);
  return "未安装 · 需下载 " + bytes(item.size);
}

function renderRow(item) {
  const [name, tools, icon] = catalog[item.id];
  let row = rows.get(item.id);
  if (!row) {
    row = el("component-row").content.firstElementChild.cloneNode(true);
    rows.set(item.id, row);
    row.querySelector(".icon").dataset.icon = icon;
    row.querySelector("strong").textContent = name;
    let platform = item.platforms.map(platformLabel).filter(Boolean).join("、");
    if (item.id === "synthesis") {
      platform = platform ? platform + " 引擎" : "引擎需在主机单独安装";
    }
    row.querySelector(".component-tools").textContent = [tools, platform].filter(Boolean).join(" · ");
    bindComponentFiles(row, api, item.id);
    row.querySelector("progress").setAttribute("aria-label", name + " 下载进度");
    row.querySelector(".component-remove").onclick = () => {
      selected = item.id;
      el("component-title").textContent = "移除 " + name + "？";
      el("component-impact").textContent = "将清除主机上此组件的文件和下载进度。再次使用" + tools + "时需重新下载。";
      dialog.returnValue = "";
      dialog.showModal();
    };
    el("component-list").append(row);
  }
  row.querySelector(".component-status").textContent = status(item) + (item.present ? " · 占用 " + bytes(item.used) : "");
  const active = downloadStages.includes(item.stage);
  const checking = ["checking", "verifying"].includes(item.stage);
  const button = row.querySelector(".component-download");
  button.hidden = item.ready;
  button.disabled = pending.has(item.id) || checking || !item.size || item.stage === "unavailable";
  button.textContent = checking ? "校验中" : active ? "暂停下载" : item.received ? "继续下载" : "下载";
  button.onclick = () => act(item.id, active ? "pause" : "download");
  const remove = row.querySelector(".component-remove");
  remove.hidden = !item.present;
  remove.disabled = pending.has(item.id) || item.inUse || active;
  const progress = row.querySelector("progress");
  progress.hidden = !active;
  progress.max = item.size || 1;
  if (item.stage === "downloading") progress.value = item.received;
  else progress.removeAttribute("value");
}

function message(value) {
  el("components-error").textContent = value;
  el("components-error").hidden = !value;
}

async function refresh() {
  clearTimeout(timer);
  const request = ++revision;
  if (page.hidden || document.hidden) return;
  let delay = 1800;
  try {
    const items = await api.status();
    if (request !== revision) return;
    for (const item of items) renderRow(item);
    el("components-total").textContent = "总占用 " + bytes(items.reduce((sum, item) => sum + item.used, 0));
    if (items.some(item => downloadStages.includes(item.stage))) delay = 400;
  } catch {
    if (request === revision) el("components-total").textContent = "读取失败，正在重试…";
  } finally {
    if (request === revision && !page.hidden && !document.hidden) timer = setTimeout(refresh, delay);
  }
}

async function act(id, action) {
  if (pending.has(id)) return;
  pending.add(id);
  rows.get(id).querySelectorAll(".component-download, .component-remove").forEach(button => { button.disabled = true; });
  message("");
  try {
    await api[action](id);
  } catch (error) {
    message(error.message || "操作失败，请重试。");
  } finally {
    pending.delete(id);
    refresh();
  }
}

whenReady(() => {
  api = toolbox().components;
  dialog.addEventListener("close", () => { if (dialog.returnValue === "remove") act(selected, "remove"); });
  new MutationObserver(refresh).observe(page, { attributes: true, attributeFilter: ["hidden"] });
  document.addEventListener("visibilitychange", refresh);
  refresh();
});
