import { inBrowser, toolbox, whenReady, downloadResult } from "./runtime.js";
import { bindFileImport } from "./file-import.js";
import { formatBytes } from "./transfer-client/format.js";

const page = document.getElementById("images");
const el = id => document.getElementById("images-" + id);
const labels = { ready: "待转换", queued: "排队中", active: "正在转换", done: "已完成", failed: "失败", cancelled: "已取消" };
let api, state, timer, busy = "", feedback = "", generation = 0;

function picker(id, options, value) {
  const select = DesktopUIKit.createSelect({ id: "images-" + id, labelledBy: "images-" + id + "-label",
    options, value, onChange: updateSettings });
  el(id + "-field").append(select);
  return select;
}

const format = picker("format", ["JPEG", "PNG", "WEBP"].map(value =>
  ({ value, label: value === "WEBP" ? "WebP" : value })), "JPEG");
const size = picker("size", [
  { value: 0, label: "保持原尺寸" },
  ...[3840, 1920, 1280, 800].map(value => ({ value, label: value + " 像素" })),
  { value: "custom", label: "自定义…" }
], 1920);
DesktopUIKit.bindNumberStepper(el("edge"));

function hidePreview() {
  el("preview").hidden = true;
  el("original").removeAttribute("src");
  el("output").removeAttribute("src");
}

function updateSettings() {
  const fmt = format.getValue();
  el("quality-field").hidden = fmt === "PNG";
  el("custom-field").hidden = size.getValue() !== "custom";
  el("value").value = el("quality").value;
  const hints = { JPEG: "透明区域填充为白色。", PNG: "使用无损编码，保留透明背景。", WEBP: "使用有损编码，保留透明背景。" };
  el("hint").textContent = hints[fmt] + (size.getValue() === 0 ? "" : " 超出最长边的图片将等比缩小。");
  hidePreview();
}

function options() {
  const edge = size.getValue() === "custom" ? el("edge").valueAsNumber : size.getValue();
  if (size.getValue() === "custom" && (!Number.isInteger(edge) || edge < 1 || edge > 32768)) {
    throw new Error("请输入 1 至 32768 之间的整数像素。");
  }
  return { format: format.getValue(), quality: Number(el("quality").value), edge };
}

function describe(img) {
  return img.format + " · " + img.width + " × " + img.height + " · " + formatBytes(img.bytes);
}

function change(before, after) {
  if (before === after) return "大小相同";
  return (after < before ? "减少 " : "增加 ") + (Math.abs(after - before) * 100 / before).toFixed(1) + "%";
}

function message(id, value = "") {
  el(id).textContent = value;
  el(id).hidden = !value;
}

function render() {
  const files = state?.items || [];
  const locked = Boolean(!state || busy || state.running);
  const rows = new Map([...el("list").children].map(row => [row.dataset.id, row]));
  const completed = files.filter(file => file.result);
  for (const file of files) {
    let row = rows.get(file.id);
    if (!row) {
      row = el("row").content.firstElementChild.cloneNode(true);
      row.dataset.id = file.id;
      row.querySelector("strong").textContent = file.name;
      row.querySelector("small").textContent = describe(file);
      el("list").append(row);
    }
    rows.delete(file.id);
    row.dataset.state = file.state;
    const result = file.result;
    row.querySelector(".images-file span").textContent = result
      ? [labels.done, describe(result), change(file.bytes, result.bytes)].join(" · ")
      : [labels[file.state], file.detail].filter(Boolean).join(" · ");
    for (const button of row.querySelectorAll("button")) button.disabled = locked;
    const save = row.querySelector("[data-action=save]");
    save.hidden = !result;
    save.textContent = inBrowser ? "下载" : "保存";
  }
  for (const row of rows.values()) row.remove();
  el("count").textContent = files.length ? " · " + files.length + " 张" : "";
  el("settings").disabled = el("files").disabled = el("clear").disabled = locked;
  el("clear").hidden = !files.length;
  el("run").disabled = locked || !files.length;
  el("stop").hidden = !state?.running;
  el("stop").disabled = Boolean(busy || state?.stopping);
  el("save").hidden = !completed.length || state.running;
  el("save").disabled = locked;
  message("notice", state?.notice);
  let summary = "";
  if (state?.running) {
    summary = state.stopping ? "正在取消…" : "正在转换 · 已处理 " +
      files.filter(file => file.state === "done" || file.state === "failed").length + " / " + files.length;
  } else {
    const parts = [];
    if (completed.length) {
      const before = completed.reduce((total, f) => total + f.bytes, 0);
      const after = completed.reduce((total, f) => total + f.result.bytes, 0);
      parts.push("完成 " + completed.length + " 张", formatBytes(before) + " → " + formatBytes(after));
    }
    for (const key of ["failed", "cancelled"]) {
      const count = files.filter(file => file.state === key).length;
      if (count) parts.push(labels[key] + " " + count + " 张");
    }
    summary = parts.join(" · ");
  }
  el("status").textContent = busy || feedback || summary;
}

async function refresh() {
  clearTimeout(timer);
  if (!api || busy || page.hidden) return;
  const request = ++generation;
  try {
    const next = await api.status();
    if (request !== generation) return;
    if (state && state.taskId !== next.taskId) {
      hidePreview();
      feedback = "";
    }
    state = next;
    render();
  } catch (error) {
    if (request === generation) message("error", error.message || String(error));
  } finally {
    if (request === generation && !page.hidden) timer = setTimeout(refresh, state?.running ? 350 : 1500);
  }
}

async function act(label, callback) {
  if (busy) return;
  clearTimeout(timer);
  ++generation;
  busy = label;
  feedback = "";
  message("error");
  render();
  try {
    await callback();
  } catch (error) {
    message("error", error.message || String(error));
  } finally {
    busy = "";
    render();
    await refresh();
  }
}

async function save(key) {
  if (inBrowser) {
    await downloadResult("images", key === "all" ? "zip" : key, state.taskId);
  } else {
    feedback = await api.save(key, state.taskId);
  }
}

async function preview(file) {
  const output = await api.preview(file.id, options());
  if (page.hidden) return;
  el("preview-title").textContent = "转换预览 · " + file.name;
  el("original-meta").textContent = describe(file);
  el("output-meta").textContent = describe(output) + " · " + change(file.bytes, output.bytes);
  el("original").src = output.before;
  el("output").src = output.after;
  el("preview").hidden = false;
  el("preview").scrollIntoView({ block: "nearest" });
}

whenReady(() => {
  api = toolbox().images;
  if (inBrowser) el("save").textContent = "下载全部 ZIP";
  el("files").onclick = () => act("正在读取图片…", () => api.choose_files());
  bindFileImport(page, el("files"), paths => act("正在读取图片…", () => api.import_files(paths)));
  el("edge").oninput = el("quality").oninput = updateSettings;
  el("hide").onclick = hidePreview;
  el("clear").onclick = () => act("正在清空队列…", () => api.remove("all", state.taskId));
  el("run").onclick = () => act("正在提交…", () => api.start(options(), state.taskId));
  el("stop").onclick = () => act("正在取消…", () => api.cancel(state.taskId));
  el("save").onclick = () => act(inBrowser ? "正在打包…" : "正在保存…", () => save("all"));
  el("list").onclick = event => {
    const button = event.target.closest("button[data-action]");
    if (!button) return;
    const id = button.closest("li").dataset.id;
    if (button.dataset.action === "preview") {
      act("正在生成预览…", () => preview(state.items.find(file => file.id === id)));
    } else if (button.dataset.action === "remove") {
      act("正在移除…", () => api.remove(id, state.taskId));
    } else {
      act("正在导出…", () => save(id));
    }
  };
  new MutationObserver(() => {
    if (page.hidden) {
      ++generation;
      clearTimeout(timer);
      hidePreview();
      page.querySelector(".custom-select.open")?.close();
    } else refresh();
  }).observe(page, { attributes: true, attributeFilter: ["hidden"] });
  updateSettings();
  render();
  refresh();
});
