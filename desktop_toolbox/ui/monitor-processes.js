import { inBrowser, toolbox } from "./runtime.js";
import { bytes } from "./format-size.js";

const element = name => document.getElementById("process-" + name);
const pageSize = 10;

export function createProcessRanking(refresh, isPaused) {
  const panel = element("panel");
  const body = element("rows");
  const search = element("search");
  const dialog = element("dialog");
  const feedback = element("feedback");
  const sorts = panel.querySelectorAll("[data-sort]");
  let samples, opener, selected, portOwner;
  let sending = false;
  let page = 0;
  let sort = "cpu";

  function confirmEnd(proc) {
    selected = proc;
    const host = inBrowser ? "主机 " + location.hostname + " 上的" : "";
    element("dialog-message").textContent = "结束" + host + "「" + (proc.name || "名称不可用") +
      "」（PID " + proc.pid + "）？该进程中尚未保存的工作可能会丢失。";
    dialog.showModal();
  }

  function processRow(proc) {
    const row = document.createElement("tr");
    const name = row.insertCell();
    name.textContent = proc.name || "名称不可用";
    name.title = name.textContent;
    row.insertCell().textContent = proc.pid;
    row.insertCell().textContent = proc.cpu == null ? "—" : proc.cpu.toFixed(1) + "%";
    row.insertCell().textContent = proc.memory == null ? "—" : bytes(proc.memory);
    const end = document.createElement("button");
    end.type = "button";
    end.className = "quiet process-end";
    end.textContent = "结束";
    end.dataset.identity = proc.pid + "/" + proc.created;
    end.setAttribute("aria-label", "结束进程 " + name.textContent + "（PID " + proc.pid + "）");
    end.disabled = sending || !!proc.protected;
    end.title = proc.protected || end.getAttribute("aria-label");
    end.onclick = () => confirmEnd(proc);
    row.insertCell().append(end);
    return row;
  }

  function render() {
    if (panel.hidden || dialog.open) return;
    const query = search.value.trim().toLowerCase();
    const matches = (samples || []).filter(proc => {
      if (portOwner) return proc.pid === portOwner.pid && proc.created === portOwner.created;
      return (proc.name || "").toLowerCase().includes(query) || String(proc.pid) === query;
    });
    matches.sort((a, b) => (b[sort] ?? -1) - (a[sort] ?? -1) || a.pid - b.pid);
    page = Math.min(page, Math.max(0, Math.ceil(matches.length / pageSize) - 1));
    const start = page * pageSize;
    const shown = matches.slice(start, start + pageSize);
    const focused = document.activeElement.dataset.identity;
    body.replaceChildren(...shown.map(processRow));
    if (focused) {
      const button = Array.from(body.querySelectorAll("button:enabled")).find(b => b.dataset.identity === focused);
      (button || search).focus({ preventScroll: true });
    }
    for (const button of sorts) {
      button.parentElement.setAttribute("aria-sort", sort === button.dataset.sort ? "descending" : "none");
    }
    let empty = "";
    if (samples === undefined) empty = isPaused() ? "采样已暂停，点击「继续」读取进程。" : "正在读取进程…";
    else if (samples === null) empty = "无法读取进程列表。";
    else if (portOwner && !shown.length) empty = "当前进程列表中未找到该端口快照中的进程。";
    else if (!shown.length) empty = query ? "没有匹配的进程。" : "没有可显示的进程。";
    element("empty").textContent = empty;
    element("count").textContent = shown.length ? (start + 1) + "–" + (start + shown.length) + " / " + matches.length + " 个进程" : "";
    element("pages").hidden = matches.length <= pageSize;
    element("prev").disabled = page === 0;
    element("next").disabled = start + pageSize >= matches.length;
  }

  function expanded(value) {
    for (const button of document.querySelectorAll('[aria-controls="process-panel"]')) {
      button.setAttribute("aria-expanded", String(value));
    }
  }

  for (const button of sorts) {
    button.onclick = () => { sort = button.dataset.sort; page = 0; render(); };
  }
  search.oninput = () => { portOwner = null; page = 0; render(); };
  element("prev").onclick = () => { page--; render(); };
  element("next").onclick = () => { page++; render(); };
  element("close").onclick = () => {
    panel.hidden = true;
    expanded(false);
    samples = undefined;
    body.replaceChildren();
    search.value = "";
    feedback.textContent = "";
    opener.focus();
  };
  element("cancel").onclick = () => dialog.close();
  dialog.onclose = () => { selected = null; render(); };
  element("confirm").onclick = async () => {
    const proc = selected;
    if (!proc || sending) return;
    sending = true;
    dialog.close();
    feedback.classList.remove("message");
    const label = (proc.name || "进程") + "（PID " + proc.pid + "）";
    feedback.textContent = "正在请求结束 " + label + "…";
    try {
      await toolbox().terminate_process(proc.pid, proc.created);
      feedback.textContent = "已向 " + label + " 发送结束请求。";
    } catch (error) {
      feedback.classList.add("message");
      feedback.textContent = label + "：" + (error.message || "结束请求失败。");
    } finally {
      sending = false;
      render();
      if (!panel.hidden) refresh();
    }
  };

  return {
    get open() { return !panel.hidden; },
    show(key, trigger, owner = null) {
      opener = trigger;
      if (owner || portOwner) search.value = owner ? String(owner.pid) : "";
      portOwner = owner;
      sort = key;
      page = 0;
      panel.hidden = false;
      expanded(true);
      render();
      search.focus();
      refresh();
    },
    update(rows) { samples = rows; render(); },
    render,
  };
}
