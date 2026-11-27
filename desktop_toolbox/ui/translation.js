"use strict";

const el = id => document.getElementById(id);
const input = el("input");
const output = el("output");
const translateButton = el("translate");
const downloadButton = el("download");
const downloadStages = ["connecting", "downloading", "verifying", "checking"];
const translationStages = ["loading", "translating"];
let api, source, target, config, state;
let pending = false;
let discardThrough = -1;
let pollTimer;

function message(text = "") {
  el("message").textContent = text;
  el("message").hidden = !text;
}

function updateControls() {
  const running = translationStages.includes(state.stage);
  input.readOnly = running || pending;
  const invalid = !input.value.trim() || source.getValue() === target.getValue();
  translateButton.disabled = pending || (!running && (!state.ready || invalid));
  translateButton.title = state.ready ? "" : "请先下载本地模型";
  el("translate-label").textContent = running ? "停止翻译" : "翻译";
  el("count").textContent = input.value.length + " / " + config.maxChars;
  el("clear").disabled = pending || running || !input.value;
  el("copy").disabled = !output.value || running || pending;
  for (const id of ["source-lang", "target-lang"]) el(id).disabled = pending || running;
  const oversized = output.value.length > input.maxLength;
  el("swap").disabled = pending || running || oversized || source.getValue() === "auto";
  let swapHint = "交换语言和文本";
  if (source.getValue() === "auto") swapHint = "请选择具体的原文语言后交换";
  if (oversized) swapHint = "译文超出单次输入长度，请分段翻译";
  el("swap").title = swapHint;
  downloadButton.disabled = pending || ["checking", "verifying"].includes(state.stage);
}

function render(snapshot) {
  if (state && snapshot.revision < state.revision) return;
  state = snapshot;
  const { stage, received, ready } = state;
  const active = downloadStages.includes(stage);
  const percent = Math.floor(100 * Math.min(received, config.size) / config.size);
  const modelLabels = {
    connecting: "正在连接下载源…",
    downloading: "正在下载 · " + percent + "% · " + (received / 1e9).toFixed(2) + " / 1.47 GB",
    verifying: "下载完成，正在校验 SHA-256…",
    checking: "正在校验本地模型…"
  };
  let status = ready ? "已就绪 · CPU 推理" : "首次使用需下载 1.47 GB";
  if (!active && !ready && received > 0) status = "已保留 " + percent + "% · 可继续下载";
  el("model-status").textContent = modelLabels[stage] || status;
  el("model-dot").classList.toggle("ready", ready);
  downloadButton.hidden = ready;
  downloadButton.textContent = active ? "暂停下载" : (received ? "继续下载" : "下载模型");
  if (["checking", "verifying"].includes(stage)) downloadButton.textContent = "校验中";
  const progress = el("progress");
  progress.hidden = !active;
  progress.max = config.size;
  if (stage === "downloading") progress.value = received;
  else progress.removeAttribute("value");

  if (state.revision > discardThrough) {
    const labels = { loading: "正在加载模型…", translating: "正在翻译…", cancelled: "已停止翻译",
                     done: "已完成 · " + state.elapsed + " 秒" };
    el("translation-status").textContent = labels[stage] || "";
    if (output.value !== state.output) output.value = state.output;
    message(state.error || "");
  }
  updateControls();
  schedulePoll();
}

function invalidateResult() {
  discardThrough = state.revision;
  output.value = "";
  el("translation-status").textContent = "";
  if (state.ready) message();
  updateControls();
}

async function invoke(action) {
  if (pending) return;
  pending = true;
  updateControls();
  message();
  try {
    await action();
    render(await api.status());
  } catch (error) {
    message(error.message || String(error));
  } finally {
    pending = false;
    updateControls();
  }
}

function schedulePoll() {
  clearTimeout(pollTimer);
  if ([...downloadStages, ...translationStages].includes(state.stage)) {
    pollTimer = window.setTimeout(poll, 180);
  }
}

async function poll() {
  try {
    render(await api.status());
  } catch (error) {
    message("无法连接桌面应用，请重新启动。");
    pollTimer = window.setTimeout(poll, 1500);
  }
}

async function initialize() {
  api = window.pywebview.api;
  config = await api.configuration();
  input.maxLength = config.maxChars;
  const options = config.languages.map(([value, label]) => ({ value, label }));
  source = DesktopUIKit.createSelect({
    id: "source-lang", options: [{ value: "auto", label: "自动识别" }, ...options],
    value: "auto", onChange: invalidateResult
  });
  target = DesktopUIKit.createSelect({
    id: "target-lang", options, value: "zh", onChange: invalidateResult
  });
  el("source-picker").append(source);
  el("target-picker").append(target);
  el("source-lang").setAttribute("aria-label", "原文语言");
  el("target-lang").setAttribute("aria-label", "目标语言");
  render(await api.status());

  input.addEventListener("input", invalidateResult);
  el("clear").onclick = () => { input.value = ""; invalidateResult(); input.focus(); };
  el("swap").onclick = () => {
    const from = source.getValue();
    const original = input.value;
    const translated = output.value;
    source.setValue(target.getValue());
    target.setValue(from);
    invalidateResult();
    if (translated) {
      input.value = translated;
      output.value = original;
      el("translation-status").textContent = "已交换";
      updateControls();
    }
    input.focus();
  };
  translateButton.onclick = () => {
    if (translationStages.includes(state.stage)) return invoke(() => api.cancel());
    return invoke(() => api.translate(input.value, source.getValue(), target.getValue()));
  };
  downloadButton.onclick = () => invoke(() =>
    downloadStages.includes(state.stage) ? api.cancel() : api.download()
  );
  el("copy").onclick = async () => {
    try {
      await navigator.clipboard.writeText(output.value);
      el("translation-status").textContent = "已复制译文";
    } catch {
      output.focus();
      output.select();
      el("translation-status").textContent = "译文已选中，请按 Ctrl+C 复制";
    }
  };
  document.addEventListener("keydown", event => {
    if (el("translation").hidden) return;
    if (event.ctrlKey && event.key === "Enter" && !event.repeat && !event.isComposing) {
      event.preventDefault();
      if (!translationStages.includes(state.stage)) translateButton.click();
    }
  });
}

function start() {
  initialize().catch(error => message("界面初始化失败。" + (error.message || error)));
}
if (window.pywebview?.api) start();
else window.addEventListener("pywebviewready", start, { once: true });
