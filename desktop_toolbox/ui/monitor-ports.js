import { inBrowser, toolbox } from "./runtime.js";

export function initializePorts(ranking) {
  const element = name => document.getElementById("port-" + name);
  const panel = element("panel");
  const open = element("open");
  const search = element("search");
  const refresh = element("refresh");
  const table = element("table");
  const status = element("status");
  let snapshot;
  let request = 0;

  function rowFor(socket) {
    const row = document.createElement("tr");
    const state = socket.protocol === "UDP" ? "已绑定" : socket.state;
    for (const value of [socket.port, socket.protocol + " / " + socket.family, socket.address,
      state, socket.name, socket.pid ?? "—"]) {
      row.insertCell().textContent = value;
    }
    const action = row.insertCell();
    if (socket.created != null) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "quiet";
      button.textContent = "查看进程";
      button.setAttribute("aria-label", "查看进程 " + socket.name + "（PID " + socket.pid + "）");
      button.onclick = () => ranking.show("cpu", button, socket);
      action.append(button);
    }
    return row;
  }

  function render() {
    if (!snapshot) return;
    const query = search.value.trim();
    const port = Number(query);
    const valid = !query || (/^[0-9]+$/.test(query) && port >= 1 && port <= 65535);
    search.setAttribute("aria-invalid", String(!valid));
    const rows = valid ? snapshot.rows.filter(socket => query ? socket.port === port
      : socket.protocol === "UDP" || socket.state === "LISTEN") : [];
    const fragment = document.createDocumentFragment();
    for (const socket of rows) fragment.append(rowFor(socket));
    element("rows").replaceChildren(fragment);
    table.hidden = !rows.length;
    if (!valid) {
      status.textContent = "请输入 1 至 65535 之间的整数端口号。";
      return;
    }
    const scope = query ? "本地端口 " + port : "监听中的 TCP 和已绑定的 UDP";
    const count = rows.length ? rows.length + " 条记录" : "未发现匹配记录";
    status.textContent = snapshot.time + " · " + scope + " · " + count;
  }

  async function read() {
    const current = ++request;
    snapshot = null;
    refresh.disabled = true;
    table.hidden = true;
    status.textContent = "正在读取主机端口表…";
    try {
      const result = await toolbox().port_snapshot();
      if (current !== request) return;
      snapshot = result;
      if (inBrowser) element("title").textContent = "主机端口占用 · " + (result.host || location.hostname);
      render();
    } catch (error) {
      if (current === request) status.textContent = error.message || "读取失败，请刷新重试。";
    } finally {
      if (current === request) refresh.disabled = false;
    }
  }

  if (inBrowser) element("title").textContent = "主机端口占用 · " + location.hostname;
  search.oninput = render;
  refresh.onclick = read;
  open.disabled = false;
  open.onclick = () => {
    if (panel.hidden) {
      panel.hidden = false;
      open.setAttribute("aria-expanded", "true");
      read();
    }
    search.focus();
  };
  element("close").onclick = () => {
    ++request;
    snapshot = null;
    search.value = "";
    search.removeAttribute("aria-invalid");
    element("rows").replaceChildren();
    panel.hidden = true;
    open.setAttribute("aria-expanded", "false");
    open.focus();
  };
}
