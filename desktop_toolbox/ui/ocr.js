import { openTranslationWith } from "./translation.js";
import { bindModelDownload } from "./model-card.js";

const el = id => document.getElementById("ocr-" + id);
const page = document.getElementById("ocr");
const editor = el("text");
const status = el("status");
let busy = false;
let api, modelState, refreshModel;

function message(text = "") {
  el("error").textContent = text;
  el("error").hidden = !text;
}

function updateControls() {
  el("paste").disabled = el("file").disabled = busy || !modelState?.ready;
  editor.readOnly = busy || el("image").hidden;
  el("copy").disabled = el("translate").disabled = busy || !editor.value.trim();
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
  const { size } = await api.configuration();
  refreshModel = bindModelDownload(page.querySelector(".model-card"), api, size, state => {
    modelState = state;
    updateControls();
  }, message);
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
