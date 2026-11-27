import { formatBytes } from "./format.js";
import { bindTextPanel } from "./text.js";

const el = id => document.getElementById(id);
const queue = [];
let online = false, uploads = false, current = null, refreshing = false, timer, manifest = "";
let textVersion = "";
const texts = bindTextPanel(el("text-panel"), async text => {
  const response = await fetch("text", { method: "POST", body: text });
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    throw new Error(detail.error || "发送失败，请重试。");
  }
});

function fileRow(name) {
  const row = document.createElement("li");
  const info = document.createElement("div");
  const title = document.createElement("strong");
  title.dir = "auto";
  title.textContent = name;
  const details = document.createElement("small");
  info.append(title, details);
  row.append(info);
  return { row, title, details };
}

async function refresh() {
  clearTimeout(timer);
  if (refreshing) return;
  refreshing = true;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch("files?textVersion=" + encodeURIComponent(textVersion),
      { cache: "no-store", signal: controller.signal });
    if (!response.ok) throw new Error();
    const data = await response.json();
    online = true;
    uploads = data.uploads;
    if (data.texts) texts.show(data.texts);
    textVersion = data.textVersion;
    el("connection").textContent = "已连接到 " + location.hostname;
    el("receive-off").hidden = uploads;
    const next = JSON.stringify(data.files);
    if (manifest !== next) {
      manifest = next;
      el("shared").replaceChildren(...data.files.map(file => {
        const { row, details } = fileRow(file.name);
        details.textContent = formatBytes(file.size);
        const link = document.createElement("a");
        link.className = "download";
        link.href = "download/" + file.id;
        link.download = file.name;
        link.textContent = "下载";
        link.setAttribute("aria-label", "下载 " + file.name);
        row.append(link);
        return row;
      }));
    }
    el("empty").hidden = data.files.length > 0;
    el("empty").textContent = "电脑还没有添加共享文件。";
  } catch {
    online = false;
    el("connection").textContent = "连接已断开，请检查网络或重新扫码。";
    el("empty").textContent = "暂时无法读取文件列表。";
    el("empty").hidden = false;
    el("receive-off").hidden = true;
    el("shared").replaceChildren();
    manifest = "";
    texts.show([]);
    textVersion = "";
  } finally {
    clearTimeout(timeout);
    refreshing = false;
    el("connection").classList.toggle("online", online);
    el("choose").disabled = !online || !uploads;
    texts.setAvailability(!online ? "连接后即可发送。" : !uploads ? "电脑已关闭接收。" : "");
    if (!document.hidden) timer = setTimeout(refresh, 4000);
    pump();
  }
}

function showJob(job, state, label) {
  job.state = state;
  job.details.textContent = label;
  job.progress.hidden = state !== "sending";
  job.button.hidden = state === "done";
  job.button.textContent = ["failed", "cancelled"].includes(state) ? "重试" : "取消";
}

function enqueue(file) {
  const job = { ...fileRow(file.name), file };
  job.progress = document.createElement("progress");
  job.progress.setAttribute("aria-label", "发送进度");
  job.progress.max = file.size || 1;
  job.row.firstChild.append(job.progress);
  job.button = document.createElement("button");
  job.button.type = "button";
  job.button.className = "text";
  job.button.onclick = () => {
    if (job.state === "sending") job.xhr.abort();
    else if (job.state === "waiting") showJob(job, "cancelled", "已取消");
    else {
      showJob(job, "waiting", "等待发送");
      refresh();
    }
  };
  job.row.append(job.button);
  showJob(job, "waiting", "等待发送 · " + formatBytes(file.size));
  el("queue").append(job.row);
  queue.push(job);
}

function pump() {
  if (current || !online || !uploads) return;
  const job = queue.find(item => item.state === "waiting");
  if (!job) return;
  current = job;
  const xhr = job.xhr = new XMLHttpRequest();
  job.progress.value = 0;
  showJob(job, "sending", "正在发送 · " + formatBytes(job.file.size));
  xhr.open("POST", "upload");
  xhr.setRequestHeader("X-File-Name", encodeURIComponent(job.file.name));
  xhr.responseType = "json";
  xhr.upload.onprogress = event => {
    job.progress.value = event.loaded;
    job.details.textContent = event.loaded === job.file.size ? "正在保存到电脑…" :
      formatBytes(event.loaded) + " / " + formatBytes(job.file.size);
  };
  xhr.onload = () => {
    if (xhr.status === 201) {
      showJob(job, "done", "已保存为 " + xhr.response.name + " · " + formatBytes(job.file.size));
      job.file = null;
    } else {
      if (xhr.status === 403) uploads = false;
      showJob(job, "failed", xhr.response?.error || "发送失败，请重试。");
    }
  };
  xhr.onabort = () => showJob(job, "cancelled", "已取消");
  xhr.onerror = () => {
    online = false;
    showJob(job, "failed", "传输已中断，请重试。");
  };
  xhr.onloadend = () => {
    job.xhr = null;
    current = null;
    if (online && uploads) pump();
    else refresh();
  };
  xhr.send(job.file);
}

el("choose").onclick = () => el("picker").click();
function addFiles(files) {
  if (!online || !uploads) return;
  for (const file of files) enqueue(file);
  pump();
}
el("picker").onchange = () => {
  addFiles(el("picker").files);
  el("picker").value = "";
};
const sendArea = el("send-area");
for (const type of ["dragover", "drop"]) {
  document.addEventListener(type, event => {
    if (event.dataTransfer.types.includes("Files")) event.preventDefault();
  });
}
sendArea.ondragover = event => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = online && uploads ? "copy" : "none";
  sendArea.classList.toggle("dragging", online && uploads);
};
sendArea.ondragleave = event => {
  if (!sendArea.contains(event.relatedTarget)) sendArea.classList.remove("dragging");
};
sendArea.ondrop = event => {
  sendArea.classList.remove("dragging");
  const files = Array.from(event.dataTransfer.items)
    .filter(item => item.kind === "file" && !item.webkitGetAsEntry?.()?.isDirectory)
    .map(item => item.getAsFile()).filter(Boolean);
  addFiles(files);
};
document.addEventListener("paste", event => {
  if (!event.clipboardData?.files.length) return;
  event.preventDefault();
  addFiles(event.clipboardData.files);
});
el("refresh").onclick = refresh;
document.addEventListener("visibilitychange", () => {
  if (document.hidden) clearTimeout(timer);
  else refresh();
});
refresh();
