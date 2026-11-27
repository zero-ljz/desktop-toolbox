import { copyText, toolbox, whenReady } from "./runtime.js";
import { downloadStages, renderModelCard } from "./model-card.js";

const el = id => document.getElementById(id);
const input = el("input");
const output = el("output");
const translateButton = el("translate");
const downloadButton = el("download");
const modelCard = el("translation").querySelector(".model-card");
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
  const { stage } = state;
  renderModelCard(modelCard, state, config.size);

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

export function openTranslationWith(text) {
  if (!state) throw new Error("翻译工具尚未就绪，请稍后重试。");
  if (pending || translationStages.includes(state.stage)) throw new Error("请等待当前翻译任务结束后再发送。");
  if (text.length > input.maxLength) {
    throw new Error(`每次最多翻译 ${input.maxLength} 个字符，请在识别结果中选中一段后再发送。`);
  }
  source.setValue("auto");
  input.value = text;
  invalidateResult();
  document.querySelector('.sidebar-item[aria-controls="translation"]').click();
  input.focus();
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
  } else if (!el("translation").hidden && !document.hidden) {
    pollTimer = window.setTimeout(poll, 1800);
  }
}

async function poll() {
  try {
    const next = await api.status();
    if (next.revision !== state.revision) render(next);
    else schedulePoll();
  } catch (error) {
    message("暂时无法连接工具箱，正在重试。");
    pollTimer = window.setTimeout(poll, 1500);
  }
}

async function initialize() {
  api = toolbox();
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

  const visible = () => { if (!el("translation").hidden && !document.hidden) poll(); };
  new MutationObserver(visible).observe(el("translation"), { attributes: true, attributeFilter: ["hidden"] });
  document.addEventListener("visibilitychange", visible);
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
    if (translationStages.includes(state.stage)) return invoke(() => api.cancel(state.taskId));
    return invoke(() => api.translate(input.value, source.getValue(), target.getValue()));
  };
  downloadButton.onclick = () => invoke(() =>
    downloadStages.includes(state.stage) ? api.cancel(state.taskId) : api.download()
  );
  el("copy").onclick = async () => {
    try {
      await copyText(output.value);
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
whenReady(start);
