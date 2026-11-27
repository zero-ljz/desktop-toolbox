import { toolbox, whenReady } from "./runtime.js";

const page = document.getElementById("awake");
const el = id => document.getElementById("awake-" + id);
const nav = document.querySelector('.sidebar-item[aria-controls="awake"]');
const stepper = DesktopUIKit.bindNumberStepper(el("minutes"));
let api, config, state, timer;
let busy = false, pollFailed = false, revision = 0;

function showError(message = "") {
  el("error").textContent = message;
  el("error").hidden = !message;
}

function render() {
  const manual = state?.manual || false;
  const tasks = state?.tasks || [];
  const active = manual || tasks.length > 0;
  const time = state?.remaining == null ? "直到手动关闭" : "剩余 " + Math.ceil(state.remaining / 60) + " 分钟";
  const taskText = tasks.length ? tasks.join("、") + "进行中" : "";
  el("state").textContent = active ? "主机正在保持唤醒" : "跟随系统电源设置";
  const details = [manual && time, active && (state.display ? "屏幕保持常亮" : "允许屏幕熄灭"), taskText];
  el("detail").textContent = active ? details.filter(Boolean).join(" · ")
    : config.system ? "可临时阻止主机因空闲而睡眠。" : "当前主机未提供可用的桌面防休眠接口。";
  page.querySelector(".awake-summary").classList.toggle("active", active);
  nav.classList.toggle("is-awake", active);
  nav.querySelector(".sidebar-label").textContent = active
    ? "保持唤醒 · " + (manual ? (state.remaining == null ? "已开启" : time) : "任务中") : "保持唤醒";

  el("settings").hidden = el("start").hidden = manual;
  el("settings").disabled = el("start").disabled = busy || !config.system;
  el("display").disabled = !config.display;
  el("display-note").textContent = config.display ? "关闭时，屏幕可按系统设置熄灭。" : "当前桌面未提供屏幕常亮接口。";
  el("stop").hidden = !manual;
  el("stop").disabled = busy;
}

function schedule() {
  clearTimeout(timer);
  if (!document.hidden) timer = setTimeout(refresh, page.hidden ? 6000 : 2000);
}

async function refresh() {
  clearTimeout(timer);
  if (busy || document.hidden) return;
  const request = ++revision;
  try {
    if (!config) {
      config = await api.configuration();
      el("minutes").max = config.maxMinutes;
      for (const option of document.querySelectorAll("[data-awake-option]")) option.hidden = !config.system;
    }
    const next = await api.status();
    if (request !== revision) return;
    state = next;
    if (pollFailed) showError();
    pollFailed = false;
    render();
  } catch (error) {
    if (request === revision) {
      pollFailed = true;
      showError(error.message || String(error));
    }
  } finally {
    if (request === revision) schedule();
  }
}

async function act(operation) {
  if (busy || !config) return;
  ++revision;
  clearTimeout(timer);
  busy = true;
  pollFailed = false;
  showError();
  render();
  try {
    state = await operation();
  } catch (error) {
    showError(error.message || String(error));
  } finally {
    busy = false;
    render();
    schedule();
  }
}

function durationChanged() {
  const timed = page.querySelector("input[name=awake-mode]:checked").value === "timed";
  el("time-row").hidden = !timed;
  el("minutes").disabled = !timed;
  stepper.refresh();
}

whenReady(() => {
  api = toolbox().awake;
  el("settings").addEventListener("change", durationChanged);
  el("form").onsubmit = event => {
    event.preventDefault();
    const minutes = el("time-row").hidden ? null : el("minutes").valueAsNumber;
    act(() => api.start(minutes, el("display").checked));
  };
  el("stop").onclick = () => act(() => api.stop());
  new MutationObserver(refresh).observe(page, { attributes: true, attributeFilter: ["hidden"] });
  document.addEventListener("visibilitychange", refresh);
  refresh();
});
