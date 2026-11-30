import { inBrowser, toolbox, whenReady } from "./runtime.js";
import { formatBytes } from "./transfer-client/format.js";
import { downloadingFFmpeg, renderFFmpegCard } from "./ffmpeg-card.js";

const page = document.getElementById("web-download");
const el = id => document.getElementById("web-download-" + id);
const stages = {
  queued: "排队中", resolving: "正在解析", downloading: "正在下载", processing: "正在处理文件",
  browser_resolving: "正在通过浏览器解析",
  stopping: "正在取消", done: "已完成", partial: "部分完成", failed: "下载失败", cancelled: "已取消"
};
const finished = new Set(["done", "partial", "failed", "cancelled"]);
const formats = {
  video: [["auto", "自动"], ["mp4", "MP4"], ["mkv", "MKV"]],
  audio: [["original", "优先保留原音轨"], ["mp3", "MP3"], ["m4a", "M4A"], ["flac", "FLAC"], ["wav", "WAV"]]
};
const options = pairs => pairs.map(([value, label]) => ({ value, label }));
let api, state, timer, busy = false, generation = 0, cookiePath = "";

function picker(id, config) {
  const label = el(id + "-field").querySelector("label");
  label.id = "web-download-" + id + "-label";
  const select = DesktopUIKit.createSelect({ id: "web-download-" + id, labelledBy: label.id, ...config });
  el(id + "-field").append(select);
  return select;
}

const previousFormat = { video: "auto", audio: "original" };
const mode = picker("mode", {
  options: options([["video", "视频"], ["audio", "仅音频"]]),
  onChange: value => {
    el("height-field").hidden = value !== "video";
    format.setOptions(options(formats[value]), previousFormat[value]);
  }
});
const format = picker("format", {
  options: options(formats.video),
  onChange: value => { previousFormat[mode.getValue()] = value; }
});
const height = picker("height", {
  options: options([[0, "最高可用"], ...[2160, 1440, 1080, 720, 480, 360].map(n => [n, "最高 " + n + "p"])]),
});

function message(text = "") {
  el("error").textContent = text;
  el("error").hidden = !text;
}

function text(node, value) {
  if (node.textContent !== value) node.textContent = value;
}

function controls() {
  const jobs = state?.jobs || [];
  el("submit").disabled = busy || !state?.engine.ready || !el("links").value.trim();
  el("choose").disabled = el("open-folder").disabled = busy || !state;
  el("choose-cookies").disabled = el("clear-cookies").disabled = busy;
  el("cancel-all").hidden = !jobs.some(job => !finished.has(job.stage) && job.stage !== "stopping");
  el("clear").hidden = !jobs.some(job => finished.has(job.stage));
  el("cancel-all").disabled = el("clear").disabled = busy;
  for (const button of el("jobs").querySelectorAll("button")) {
    button.disabled = busy || (button.dataset.action === "retry" && !state?.engine.ready);
  }
  if (state) renderFFmpegCard(el("engine"), state.engine, busy);
}

function selectCookieFile(path) {
  cookiePath = path;
  el("cookie-name").textContent = path ? path.split(/[\\/]/).pop() : "支持 Netscape 格式的 cookies.txt";
  el("clear-cookies").hidden = !path;
}

function addJob(id) {
  const row = document.createElement("li");
  row.dataset.id = id;
  row.innerHTML = `
    <div class="web-download-job-head">
      <div class="web-download-job-text">
        <strong dir="auto"></strong>
        <small class="media-muted web-download-source" dir="ltr"></small>
      </div>
      <div class="web-download-buttons">
        <button type="button" class="quiet" data-action="cancel">取消</button>
        <button type="button" class="quiet" data-action="retry">重试</button>
      </div>
    </div>
    <small class="media-muted web-download-stage"></small>
    <progress class="progress-bar" aria-label="当前音视频流的下载进度" max="100" hidden></progress>
    <small class="web-download-problem" hidden></small>
    <ul class="web-download-files"></ul>`;
  return row;
}

function renderJob(row, job) {
  text(row.querySelector("strong"), job.name || job.url);
  const source = row.querySelector(".web-download-source");
  text(source, job.url);
  source.hidden = !job.name;
  const progress = row.querySelector("progress");
  progress.hidden = !["resolving", "browser_resolving", "downloading", "processing", "stopping"].includes(job.stage);
  if (job.percent == null) progress.removeAttribute("value");
  else progress.value = job.percent;
  const eta = job.eta >= 60 ? Math.ceil(job.eta / 60) + " 分钟" : job.eta + " 秒";
  const { mode, format, height, playlist } = job.options;
  const description = [
    mode === "video" ? "视频" : "音频",
    formats[mode].find(([value]) => value === format)?.[1],
    mode === "video" && height && "最高 " + height + "p",
    playlist && "播放列表"
  ];
  const details = [...description, stages[job.stage], job.percent != null && job.percent + "%",
    job.speed > 0 && formatBytes(Math.round(job.speed)) + "/s", job.eta > 0 && "剩余约 " + eta,
    job.files.length && "已保存 " + job.files.length + " 个文件"];
  text(row.querySelector(".web-download-stage"), details.filter(Boolean).join(" · "));
  const error = row.querySelector(".web-download-problem");
  text(error, job.error || "");
  error.hidden = !job.error;
  row.querySelector("[data-action=cancel]").hidden = finished.has(job.stage) || job.stage === "stopping";
  row.querySelector("[data-action=retry]").hidden = !["partial", "failed", "cancelled"].includes(job.stage);

  const list = row.querySelector(".web-download-files");
  for (const file of job.files.slice(list.children.length)) {
    const item = document.createElement("li");
    const label = document.createElement("span");
    label.dir = "auto";
    label.textContent = file.name + " · " + formatBytes(file.size);
    const button = document.createElement("button");
    button.type = "button";
    button.className = "quiet";
    button.dataset.action = "open";
    button.dataset.file = file.id;
    button.textContent = inBrowser ? "下载到此设备" : "定位文件";
    item.append(label, button);
    list.append(item);
  }
}

function render(next) {
  state = next;
  const list = el("jobs");
  const rows = new Map([...list.children].map(row => [row.dataset.id, row]));
  for (const job of next.jobs) {
    renderJob(rows.get(job.id) || list.appendChild(addJob(job.id)), job);
    rows.delete(job.id);
  }
  for (const row of rows.values()) row.remove();
  text(el("folder"), next.folder);
  text(el("count"), next.jobs.length ? next.jobs.length + " 项" : "");
  el("empty").hidden = next.jobs.length > 0;
  controls();
}

async function refresh() {
  clearTimeout(timer);
  if (page.hidden || busy) return;
  const request = ++generation;
  try {
    const next = await api.status();
    if (request === generation) render(next);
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

whenReady(() => {
  api = toolbox().web_download;
  el("links").oninput = controls;
  el("form").onsubmit = event => {
    event.preventDefault();
    act(async () => {
      const input = el("links");
      const value = input.value;
      const settings = [value, mode.getValue(), format.getValue(), height.getValue(), el("playlist").checked];
      if (cookiePath) {
        await api.enqueue_authenticated(...settings, cookiePath);
        selectCookieFile("");
      } else {
        await api.enqueue(...settings);
      }
      if (input.value === value) input.value = "";
    });
  };
  el("engine-button").onclick = () => act(() =>
    downloadingFFmpeg(state.engine.stage) ? api.pause_download() : api.download_engine());
  el("choose").onclick = () => act(() => api.choose_folder());
  el("open-folder").onclick = () => act(() => api.open_folder());
  el("choose-cookies").onclick = () => act(async () => {
    const file = await api.choose_cookie_file();
    if (file) selectCookieFile(file);
  });
  el("clear-cookies").onclick = () => selectCookieFile("");
  el("cancel-all").onclick = () => act(() => api.cancel());
  el("clear").onclick = () => act(() => api.clear_finished());
  el("jobs").onclick = event => {
    const button = event.target.closest("button");
    if (!button) return;
    const id = button.closest("[data-id]").dataset.id;
    const actions = { cancel: () => api.cancel(id), retry: async () => {
      if (cookiePath) {
        await api.retry_authenticated(id, cookiePath);
        selectCookieFile("");
      } else {
        await api.retry(id);
      }
    },
      open: () => api.open_output(button.dataset.file) };
    act(actions[button.dataset.action]);
  };
  new MutationObserver(() => {
    if (page.hidden) {
      ++generation;
      clearTimeout(timer);
      page.querySelector(".custom-select.open")?.close();
    } else refresh();
  }).observe(page, { attributes: true, attributeFilter: ["hidden"] });
  refresh();
});
