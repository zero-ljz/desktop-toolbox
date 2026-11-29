import { copyText, downloadResult, inBrowser, toolbox, whenReady } from "./runtime.js";
import { bindFileImport } from "./file-import.js";
import { formatBytes } from "./transfer-client/format.js";
import { bindTextPanel } from "./transfer-client/text.js";

const el = id => document.getElementById("transfer-" + id);
const page = document.getElementById("transfer");
const networkPicker = DesktopUIKit.createSelect({ id: "transfer-network" });
networkPicker.trigger.disabled = true;
el("network-picker").replaceWith(networkPicker);
let api, state, busy = false, revision = 0, timer, loadedSettings = false;
const texts = bindTextPanel(el("text"), async text => {
  await api.send_text(text, state.url);
  await refresh();
});

function message(text = "") {
  el("error").textContent = text;
  el("error").hidden = !text;
}

function controls() {
  for (const id of ["files", "uploads", "choose", "open", "refresh", "stop"]) el(id).disabled = busy || !state;
  networkPicker.trigger.disabled = busy || !loadedSettings;
  if (networkPicker.trigger.disabled) networkPicker.close();
  for (const id of ["start", "port", "public-url"]) el(id).disabled = busy || !loadedSettings;
  el("clear").disabled = busy || !state?.jobs.some(job => job.state !== "active");
  el("clear-texts").disabled = busy;
  texts.setAvailability(state?.url ? "" : "开启共享后即可发送。");
}

function rows(list, items, update) {
  const existing = new Map([...list.children].map(row => [row.dataset.id, row]));
  for (const [index, item] of items.entries()) {
    let row = existing.get(item.id);
    if (!row) {
      row = document.createElement("li");
      row.dataset.id = item.id;
      const info = document.createElement("div");
      const name = document.createElement("span");
      name.dir = "auto";
      info.append(name, document.createElement("small"));
      const button = document.createElement("button");
      button.type = "button";
      button.className = "quiet";
      row.append(info, button);
    }
    if (list.children[index] !== row) list.insertBefore(row, list.children[index] || null);
    existing.delete(item.id);
    row.querySelector("span").textContent = item.name;
    update(row, item);
  }
  for (const row of existing.values()) row.remove();
}

function render(next) {
  if (next.texts) {
    texts.show(next.texts);
    el("clear-texts").hidden = !next.texts.length;
    el("clear-texts").onclick = () => act(() => api.clear_texts(next.url, next.texts[0].id));
  }
  state = next;
  const online = Boolean(state.url);
  el("status").textContent = online ? "共享中" : "共享未开启";
  el("status").classList.toggle("online", online);
  el("setup").hidden = online;
  el("session").hidden = !online;
  if (state.qr && el("qr").getAttribute("src") !== state.qr) el("qr").src = state.qr;
  if (!online) el("qr").removeAttribute("src");
  if (el("url").value !== state.url) el("url").value = state.url;
  el("folder").textContent = state.folder;
  el("uploads").checked = state.uploads;
  el("count").textContent = state.files.length + " 个文件";
  el("drop-notice").textContent = state.dropNotice;
  el("drop-notice").hidden = !state.dropNotice;
  rows(el("shared"), state.files, (row, file) => {
    row.querySelector("small").textContent = formatBytes(file.size);
    const button = row.querySelector("button");
    button.textContent = "移除";
    button.disabled = busy;
    button.onclick = () => act(() => api.remove(file.id));
  });
  const labels = { active: "传输中", done: "已完成", cancelled: "已取消", failed: "失败" };
  rows(el("jobs"), state.jobs, (row, job) => {
    const direction = job.direction === "send" ? "发往" : "来自";
    const size = job.state === "done" ? formatBytes(job.size) : formatBytes(job.bytes) + " / " + formatBytes(job.size);
    row.querySelector("small").textContent = [direction + " " + job.peer, size, labels[job.state], job.error]
      .filter(Boolean).join(" · ");
    const button = row.querySelector("button");
    const received = inBrowser && job.state === "done" && job.direction === "receive";
    button.textContent = received ? "下载" : "取消";
    button.hidden = !received && job.state !== "active";
    button.disabled = busy;
    button.onclick = () => act(() => received ? downloadResult("transfer", job.id) : api.cancel(job.id));
    let bar = row.querySelector("progress");
    if (job.state === "active") {
      if (!bar) {
        bar = document.createElement("progress");
        bar.className = "progress-bar";
        bar.setAttribute("aria-label", "文件传输进度");
        row.firstElementChild.append(bar);
      }
      bar.max = job.size || 1;
      bar.value = job.bytes;
    } else if (bar) bar.remove();
  });
  el("empty").hidden = state.jobs.length > 0;
  controls();
}

async function refresh() {
  clearTimeout(timer);
  if (!api || busy || page.hidden) return;
  const request = ++revision;
  try {
    const next = await api.status(state?.textVersion ?? null);
    if (request === revision) render(next);
  } catch (error) {
    if (request === revision) message(error.message || "无法读取共享状态。");
  } finally {
    if (request === revision && !page.hidden) timer = setTimeout(refresh, 900);
  }
}

async function act(action) {
  if (busy) return;
  busy = true;
  ++revision;
  clearTimeout(timer);
  controls();
  message();
  try {
    await action();
  } catch (error) {
    message(error.message || String(error));
  } finally {
    busy = false;
    controls();
    await refresh();
  }
}

async function networks() {
  const addresses = await api.networks();
  let selected = networkPicker.getValue();
  if (!loadedSettings) {
    const saved = await api.connection_settings();
    selected = saved.address || "auto";
    el("port").value = saved.port;
    el("public-url").value = saved.publicUrl;
  }
  const options = [
    { value: "auto", label: "自动（局域网）" },
    { value: "127.0.0.1", label: "127.0.0.1（仅本机）" },
    { value: "0.0.0.0", label: "0.0.0.0（所有网卡）" },
    ...addresses.map(ip => ({ value: ip, label: ip }))
  ];
  if (selected && !options.some(option => option.value === selected)) {
    options.push({ value: selected, label: selected + "（当前不可用）" });
  }
  networkPicker.setOptions(options, selected || "auto");
  loadedSettings = true;
  controls();
}

function initialize() {
  api = toolbox().transfer;
  const visit = () => {
    if (page.hidden) {
      clearTimeout(timer);
      networkPicker.close();
    } else act(networks);
  };
  new MutationObserver(visit).observe(page, { attributes: true, attributeFilter: ["hidden"] });
  el("refresh").onclick = () => act(networks);
  el("setup").addEventListener("invalid", () => { el("network-options").open = true; }, true);
  el("setup").onsubmit = event => {
    event.preventDefault();
    const selected = networkPicker.getValue();
    const address = selected === "auto" ? "" : selected;
    const port = el("port").valueAsNumber;
    const url = el("public-url").value.trim();
    act(() => api.start(address, port, url));
  };
  el("stop").onclick = () => act(() => api.stop());
  el("files").onclick = () => act(() => api.choose_files());
  el("uploads").onchange = () => act(() => api.set_uploads(el("uploads").checked));
  el("choose").onclick = () => act(() => {
    if (!inBrowser) return api.choose_folder();
    const name = window.prompt("保存到主机的 Downloads 目录下。输入接收子目录名称：", "桌面工具箱接收");
    if (name) return api.receive_folder(name);
  });
  el("open").onclick = () => act(() => api.open_folder());
  el("clear").onclick = () => act(() => api.clear_history());
  el("copy").onclick = async () => {
    try {
      await copyText(el("url").value);
      el("copy").textContent = "已复制";
      setTimeout(() => { el("copy").textContent = "复制链接"; }, 1500);
    } catch {
      el("url").select();
      message("已选中链接，按 Ctrl + C 复制。");
    }
  };
  bindFileImport(page, el("files"), paths => act(() => api.import_files(paths)));
  visit();
}

whenReady(initialize);
