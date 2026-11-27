import { openTranslationWith } from "./translation.js";
import { downloadStages, renderModelCard } from "./model-card.js";

const el = id => document.getElementById("ocr-" + id);
const page = document.getElementById("ocr");
const editor = el("text");
const status = el("status");
let busy = false;
let api, modelSize, modelState, pollTimer;
let downloadPending = false;

function message(text = "") {
  el("error").textContent = text;
  el("error").hidden = !text;
}

function updateControls() {
  el("paste").disabled = el("file").disabled = busy || !modelState?.ready;
  el("download").disabled = downloadPending || !modelState || ["checking", "verifying"].includes(modelState.stage);
  editor.readOnly = busy || el("image").hidden;
  el("copy").disabled = el("translate").disabled = busy || !editor.value.trim();
}

async function refreshModel() {
  clearTimeout(pollTimer);
  try {
    const state = await api.status();
    if (modelState && state.revision < modelState.revision) return;
    modelState = state;
    renderModelCard(page.querySelector(".model-card"), state, modelSize);
    if (state.error) message(state.error);
    updateControls();
    if (downloadStages.includes(state.stage)) pollTimer = setTimeout(refreshModel, 250);
  } catch (error) {
    message(error.message || "暂时无法连接桌面应用，正在重试。");
    pollTimer = setTimeout(refreshModel, 1500);
  }
}

function setZoom(zoomed) {
  el("preview").classList.toggle("is-zoomed", zoomed);
  el("zoom").setAttribute("aria-pressed", String(zoomed));
  el("zoom").textContent = zoomed ? "适应窗口" : "放大预览";
}

async function recognize(action) {
  if (busy || !modelState?.ready) return;
  busy = true;
  updateControls();
  const previous = status.textContent;
  status.textContent = "正在读取并识别图片…";
  message();
  try {
    const result = await action();
    if (!result) {
      status.textContent = previous;
      return;
    }
    el("image").src = result.preview;
    el("image").hidden = el("zoom").hidden = false;
    el("placeholder").hidden = true;
    setZoom(false);
    el("name").textContent = result.name;
    editor.value = result.text;
    status.textContent = result.text ? "识别完成" : "未识别到文字";
  } catch (error) {
    status.textContent = previous;
    await refreshModel();
    message(error.message || String(error));
  } finally {
    busy = false;
    updateControls();
  }
}

async function initialize() {
  api = window.pywebview.api.ocr;
  modelSize = (await api.configuration()).size;
  el("download").onclick = async () => {
    if (downloadPending) return;
    downloadPending = true;
    message();
    updateControls();
    try {
      if (downloadStages.includes(modelState.stage)) await api.cancel();
      else await api.download();
      await refreshModel();
    } catch (error) {
      message(error.message || String(error));
    } finally {
      downloadPending = false;
      updateControls();
    }
  };
  const paste = () => recognize(() => api.paste());
  el("paste").onclick = paste;
  el("file").onclick = () => recognize(() => api.open_file());
  el("zoom").onclick = () => setZoom(el("zoom").getAttribute("aria-pressed") !== "true");
  editor.oninput = () => { message(); updateControls(); };
  el("copy").onclick = async () => {
    try {
      await navigator.clipboard.writeText(editor.value);
      status.textContent = "已复制全文";
    } catch {
      editor.focus();
      editor.select();
      status.textContent = "已选中全文，请按 Ctrl+C 复制";
    }
  };
  el("translate").onclick = () => {
    const selected = editor.value.slice(editor.selectionStart, editor.selectionEnd);
    try {
      message();
      openTranslationWith(selected.trim() ? selected : editor.value);
    } catch (error) {
      message(error.message);
    }
  };
  document.addEventListener("keydown", event => {
    if (page.hidden || event.target === editor || event.isComposing || event.repeat) return;
    if (event.ctrlKey && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "v") {
      event.preventDefault();
      paste();
    }
  });
  // Let normal text paste edit the result. An image paste starts a new recognition.
  editor.addEventListener("paste", event => {
    if (page.hidden || !event.clipboardData?.files.length) return;
    event.preventDefault();
    paste();
  });
  await refreshModel();
}

function start() {
  initialize().catch(error => message("图片识别工具初始化失败。" + (error.message || error)));
}
if (window.pywebview?.api) start();
else window.addEventListener("pywebviewready", start, { once: true });
