import { bindFileImport } from "./file-import.js";
import { bytes } from "./format-size.js";
import { inBrowser, toolbox, whenReady } from "./runtime.js";

const el = id => document.getElementById("file-downloader-" + id);
const page = document.getElementById("file-downloader");
const stages = { queued: "排队中", downloading: "下载中", paused: "已暂停", failed: "下载失败",
  publishing: "正在保存", done: "已完成" };
const kinds = { http: "直链", magnet: "磁力", torrent: "BT 种子" };
const canPause = job => ["queued", "downloading"].includes(job.stage);
let api, state, timer, generation = 0, busy = false, filter = "all", editingLimits = false;

function text(node, value) {
  if (node.textContent !== value) node.textContent = value;
}

function message(value = "") {
  text(el("error"), value);
  el("error").hidden = !value;
}

function controls() {
  const jobs = state?.jobs || [];
  const disabled = busy || !state;
  for (const id of ["choose-folder", "open-folder", "torrents", "pause-all", "resume-all", "clear", "save-limits"]) {
    el(id).disabled = disabled;
  }
  el("add").disabled = disabled || !el("links").value.trim();
  el("pause-all").hidden = !jobs.some(canPause);
  el("resume-all").hidden = !jobs.some(job => job.stage === "paused");
  el("clear").hidden = !jobs.some(job => job.stage === "done");
  for (const button of el("jobs").querySelectorAll("button")) button.disabled = disabled;
  if (!state) return;
  const engine = state.engine;
  const installing = ["checking", "connecting", "downloading", "verifying"].includes(engine.stage);
  el("engine").hidden = engine.ready;
  el("install").hidden = !engine.installable;
  el("install").disabled = busy || installing;
  el("refresh-engine").disabled = busy;
  el("engine-progress").hidden = !installing;
  el("engine-progress").max = engine.size;
  el("engine-progress").value = engine.received;
  text(el("engine-hint"), engine.error || (installing ? "正在下载或校验 aria2…" : engine.installable
    ? "首次使用需安装 aria2，安装完成后自动处理队列。" : engine.hint));
}

function addRow(id) {
  const row = document.createElement("li");
  row.dataset.id = id;
  row.innerHTML = `<div class="file-downloader-row">
    <strong class="file-downloader-job-name" dir="auto"></strong>
    <div class="file-downloader-actions">
      <button class="quiet" type="button" data-action="pause">暂停</button>
      <button class="quiet" type="button" data-action="resume">继续</button>
      <button class="quiet" type="button" data-action="retry">重试</button>
      <button class="quiet" type="button" data-action="locate">定位文件</button>
      <button class="quiet" type="button" data-action="remove">移除任务</button>
    </div>
  </div>
  <p class="file-downloader-muted file-downloader-job-detail"></p>
  <progress class="progress-bar" aria-label="下载进度" max="100"></progress>
  <p class="file-downloader-muted file-downloader-job-error" hidden></p>`;
  return row;
}

function renderJob(row, job) {
  const label = row.querySelector("strong");
  text(label, job.name);
  label.title = job.output || (job.kind === "torrent" ? job.name : job.source);
  const { received, total, speed, stage } = job;
  const progress = row.querySelector("progress");
  progress.hidden = ["queued", "done", "failed"].includes(stage) || (!total && stage === "paused");
  if (total) progress.value = Math.min(100, 100 * received / total);
  else progress.removeAttribute("value");
  const eta = speed && total > received ? Math.ceil((total - received) / speed) : 0;
  const size = total ? bytes(received) + " / " + bytes(total) : received ? bytes(received) : "";
  const transfer = stage === "downloading" && !total && job.kind === "magnet" ? "正在获取种子信息" : stages[stage];
  text(row.querySelector(".file-downloader-job-detail"), [kinds[job.kind], transfer, size,
    speed > 0 && bytes(speed) + "/s", eta > 0 && "剩余约 " + (eta < 60 ? eta + " 秒" : Math.ceil(eta / 60) + " 分钟")]
    .filter(Boolean).join(" · "));
  const error = row.querySelector(".file-downloader-job-error");
  text(error, job.error);
  error.hidden = !job.error;
  const visible = { pause: canPause(job), resume: stage === "paused", retry: stage === "failed",
    locate: stage === "done", remove: stage !== "publishing" };
  for (const button of row.querySelectorAll("[data-action]")) button.hidden = !visible[button.dataset.action];
}

function render(next) {
  state = next;
  text(el("folder"), next.folder);
  el("folder").title = next.folder;
  if (!editingLimits) {
    el("concurrency").value = next.concurrency;
    el("speed").value = next.speed;
  }
  const active = next.jobs.filter(job => job.stage === "downloading");
  const speed = active.reduce((sum, job) => sum + job.speed, 0);
  text(el("count"), next.jobs.length ? [next.jobs.length + " 项", active.length && active.length + " 项下载中",
    speed > 0 && bytes(speed) + "/s"].filter(Boolean).join(" · ") : "");
  el("count").hidden = !next.jobs.length;
  el("filters").hidden = !next.jobs.length;
  const jobs = next.jobs.filter(job => filter === "all" || ((job.stage === "done") === (filter === "done")));
  const list = el("jobs");
  const rows = new Map([...list.children].map(row => [row.dataset.id, row]));
  for (const job of jobs) {
    renderJob(rows.get(job.id) || list.appendChild(addRow(job.id)), job);
    rows.delete(job.id);
  }
  for (const row of rows.values()) row.remove();
  el("empty").hidden = Boolean(jobs.length);
  text(el("empty"), filter === "all" ? "暂无下载任务。" : "此筛选下没有任务。");
  controls();
}

async function refresh() {
  clearTimeout(timer);
  if (page.hidden || busy) return;
  const request = ++generation;
  try {
    const next = await api.status();
    if (request === generation) {
      render(next);
      if (next.error || el("error").dataset.background === "true") message(next.error);
      el("error").dataset.background = String(Boolean(next.error));
    }
  } catch (error) {
    if (request === generation) message(error.message || String(error));
  } finally {
    if (request === generation && !page.hidden) timer = setTimeout(refresh, 750);
  }
}

async function act(action) {
  if (busy) return;
  busy = true;
  ++generation;
  clearTimeout(timer);
  message();
  el("error").dataset.background = "false";
  controls();
  try {
    await action();
  } catch (error) {
    message(error.message || String(error));
  } finally {
    busy = false;
    controls();
    refresh();
  }
}

if (!inBrowser) whenReady(() => {
  api = toolbox().file_downloader;
  const links = el("links");
  links.oninput = controls;
  el("form").onsubmit = event => {
    event.preventDefault();
    act(async () => {
      const value = links.value;
      await api.enqueue(value);
      if (links.value === value) links.value = "";
    });
  };
  bindFileImport(page, el("torrents"), paths => act(() => api.import_torrents(paths)));
  el("limits-form").oninput = () => { editingLimits = true; };
  el("limits-form").onsubmit = event => {
    event.preventDefault();
    act(async () => {
      await api.set_limits(el("concurrency").valueAsNumber, el("speed").valueAsNumber);
      editingLimits = false;
    });
  };
  const actions = { "choose-folder": "choose_folder", "open-folder": "open_folder", torrents: "choose_torrents",
    "pause-all": "pause", "resume-all": "resume", clear: "clear_completed", install: "install_engine",
    "refresh-engine": "refresh_engine" };
  for (const [id, method] of Object.entries(actions)) el(id).onclick = () => act(() => api[method]());
  el("filters").onclick = event => {
    const button = event.target.closest("button");
    if (!button || !state) return;
    filter = button.dataset.filter;
    for (const item of el("filters").children) item.setAttribute("aria-pressed", String(item === button));
    render(state);
  };
  el("jobs").onclick = event => {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const id = button.closest("[data-id]").dataset.id;
    const job = state.jobs.find(item => item.id === id);
    if (button.dataset.action === "remove" && job?.stage !== "done" &&
        !window.confirm("移除此任务并清理未完成的下载？")) return;
    act(() => api[button.dataset.action](id));
  };
  new MutationObserver(() => {
    if (page.hidden) {
      ++generation;
      clearTimeout(timer);
    } else refresh();
  }).observe(page, { attributeFilter: ["hidden"] });
  refresh();
});
