import { copyText, toolbox, whenReady } from "./runtime.js";
import { bindDnsEditor } from "./network-dns-editor.js";
import { drawLatency } from "./network-chart.js";

const el = id => document.getElementById("net-" + id);
const page = document.getElementById("network");
let api, config, loadingConfig = false, discoveryVersion = 0;
let job = { id: 0, stage: "idle" }, mode = "trace", changing = false, revision = 0, timer;
let tcpPage = 1;
const modes = {
  trace: { start: "开始查询", title: "路径结果", hint: "输入目标，查看沿途节点和每一跳的延迟。" },
  quality: { start: "开始测量", title: "连接质量", hint: "输入目标，同时测量目标与网关的往返延迟。" },
  tcp: { start: "开始检测", title: "端口检测结果", hint: "输入目标和端口，检测工具箱主机到目标的 TCP 连接。" }
};
const tcpLabels = { connected: "已连通", refused: "连接被拒绝", timeout: "超时", unreachable: "不可达", error: "连接错误" };
const active = () => ["running", "stopping"].includes(job.stage);
const visible = () => api && !page.hidden && !document.hidden;
const node = (tag, text, cls) => {
  const item = document.createElement(tag);
  if (text != null) item.textContent = text;
  if (cls) item.className = cls;
  return item;
};
function message(id, text = "") {
  el(id).textContent = text;
  el(id).hidden = !text;
}
function action(text, callback) {
  const b = node("button", text, "quiet");
  b.type = "button";
  b.onclick = callback;
  return b;
}
function select(id, options, onChange) {
  const picker = DesktopUIKit.createSelect({ id: "net-" + id, options, onChange });
  el(id + "-picker").replaceWith(picker);
  return picker;
}
const iface = select("interface", [], () => discover());
const duration = select("duration", [{ value: 60, label: "60 秒" }, { value: 0, label: "持续采样" }]);
const record = select("record", ["A", "AAAA", "CNAME"].map(value => ({ value, label: value })));

function facts(items) {
  const dl = node("dl", null, "net-facts");
  for (const [name, value] of items) dl.append(node("dt", name), node("dd", value || "—"));
  return dl;
}
function adapterDetails(adapter) {
  const details = node("details", null, "net-adapter");
  details.open = adapter.default;
  const summary = node("summary");
  summary.append(node("strong", adapter.name), node("small", [adapter.up ? "已连接" : "未连接",
    adapter.default ? "默认出口" : ""].filter(Boolean).join(" · ")));
  const addresses = adapter.ips.map(a => a.ip + (a.prefix == null ? "" : "/" + a.prefix));
  details.append(summary, facts([["IP 地址", addresses.join("\n")], ["MAC 地址", adapter.mac],
    ["默认网关", adapter.gateways.join("\n")], ["网卡 DNS", adapter.dns.join("\n")],
    ["MTU", adapter.mtu ? adapter.mtu + " 字节" : ""], ["链路速率", adapter.speed > 0 ? adapter.speed + " Mbps" : ""]]));
  const edit = action("编辑 DNS", () => openDnsEditor(adapter.name));
  edit.classList.add("net-edit");
  edit.dataset.interface = adapter.name;
  details.append(edit);
  return details;
}
async function loadConfig() {
  if (loadingConfig || !api) return;
  loadingConfig = true;
  el("refresh").disabled = true;
  message("error");
  try {
    const previous = iface.getValue();
    config = await api.configuration();
    el("host").textContent = config.host;
    const primary = config.interfaces.filter(i => i.default);
    const others = config.interfaces.filter(i => !i.default);
    if (!primary.length && others.length) primary.push(others.shift());
    el("adapters").replaceChildren(...primary.map(adapterDetails));
    if (others.length) {
      const group = node("details", null, "net-adapter");
      group.append(node("summary", "其他网卡（" + others.length + "）"), ...others.map(adapterDetails));
      el("adapters").append(group);
    }
    el("system-dns").textContent = "系统 DNS · " + (config.dns.join("、") || "未获取到服务器地址");
    const options = config.interfaces.filter(i => i.up && i.ips.length).map(i => ({
      value: i.name, label: i.name + (i.default ? " · 默认出口" : "")
    }));
    iface.setOptions(options, options.some(o => o.value === previous) ? previous : options[0]?.value);
    iface.trigger.disabled = !options.length;
    if (pivot.getValue() === "net-devices" || previous !== iface.getValue()) void discover();
  } catch (error) {
    message("error", error.message);
    el("discover").disabled = false;
  } finally {
    loadingConfig = false;
    el("refresh").disabled = false;
  }
}
function deviceRow(device) {
  const row = node("div", null, "net-device");
  const details = node("details");
  const summary = node("summary");
  const ip = device.ips[0];
  summary.append(node("strong", device.name || device.roles[0] || "未命名设备"),
    node("small", device.roles.filter(r => device.name || r !== device.roles[0]).join(" · ")),
    node("span", ip + " · 最近发现 " + new Date(device.seen * 1000).toLocaleTimeString(), "net-address"));
  details.append(summary, facts([["IP 地址", device.ips.join("\n")], ["MAC 地址", device.mac],
    ["发现来源", device.sources.join("、")], ["公告服务", device.services.join("\n")]]));
  const actions = node("div", null, "net-actions");
  actions.append(action("复制 IP", async event => {
    const b = event.currentTarget;
    try { await copyText(ip); b.textContent = "已复制"; setTimeout(() => { b.textContent = "复制 IP"; }, 1500); }
    catch (error) { message("error", error.message); }
  }), action("诊断此设备", () => diagnose(ip)));
  for (const url of device.urls) {
    const link = node("a", "打开管理页");
    link.href = url; link.target = "_blank"; link.rel = "noopener noreferrer";
    actions.append(link);
  }
  row.append(details, actions);
  return row;
}
async function discover() {
  if (!config) { await loadConfig(); return; }
  const version = ++discoveryVersion;
  const name = iface.getValue();
  const selected = config.interfaces.find(i => i.name === name);
  el("subnets").textContent = [...new Set((selected?.ips || []).map(i => i.subnet).filter(Boolean))].join(" · ");
  el("device-list").replaceChildren();
  message("error"); message("device-notes");
  el("discover").disabled = true;
  el("device-status").textContent = name ? "正在发现设备…" : "没有已连接的网卡";
  if (!name) return;
  try {
    const result = await api.discover(name);
    if (version !== discoveryVersion) return;
    el("device-list").replaceChildren(...result.devices.map(deviceRow));
    el("device-status").textContent = result.devices.length + " 台设备";
    message("device-notes", result.notes.join(" "));
  } catch (error) {
    if (version === discoveryVersion) {
      message("error", error.message);
      el("device-status").textContent = "发现失败";
    }
  } finally {
    if (version === discoveryVersion) el("discover").disabled = false;
  }
}
el("refresh").onclick = loadConfig;
el("discover").onclick = discover;
el("monitor").onclick = () => {
  document.querySelector('.sidebar-item[aria-controls="monitor"]').click();
  document.querySelector('input[name="monitor-view"][value="network"]').click();
};

function tabChanged() {
  message("error");
  clearTimeout(timer);
  if (pivot.getValue() === "net-diagnostics") { renderJob(); void poll(); }
}
const pivot = DesktopUIKit.bindPivot(el("pivot"), { onChange: tabChanged });
function setMode(next) {
  mode = next;
  page.querySelector('input[name="net-mode"][value="' + mode + '"]').checked = true;
  el("duration-field").hidden = mode !== "quality";
  el("ports-field").hidden = mode !== "tcp";
  el("start").textContent = modes[mode].start;
  el("result-title").textContent = modes[mode].title;
}
el("modes").onchange = event => { setMode(event.target.value); renderJob(); };
function tr(cells) {
  const row = node("tr");
  row.append(...cells.map(value => node("td", value)));
  return row;
}
function chart() {
  if (pivot.getValue() === "net-diagnostics" && mode === "quality" && job.mode === mode) {
    drawLatency(el("chart"), job.samples, Boolean(job.gateway));
  }
}
function renderTcp(tcp) {
  el("tcp-range").hidden = tcp.total === 1;
  el("tcp-progress").max = tcp.total;
  el("tcp-progress").value = tcp.checked;
  el("tcp-counts").textContent = Object.entries(tcp.counts)
    .filter(([key, n]) => key === "connected" || n > 0)
    .map(([key, n]) => tcpLabels[key] + " " + n).join(" · ");
  el("tcp-table").hidden = !tcp.rows.length;
  const empty = tcp.connectedOnly ? "暂无已连通的端口。" : "暂无检测结果。";
  message("tcp-empty", tcp.rows.length || job.error ? "" : empty);
  el("tcp-rows").replaceChildren(...tcp.rows.map(r => {
    const status = tcpLabels[r.status] + (r.detail ? " · " + r.detail : "");
    const row = tr([r.port, status, r.ms == null ? "—" : r.ms + " ms"]);
    if (r.status === "connected") row.cells[1].className = "net-connected";
    return row;
  }));
  el("tcp-pages").hidden = tcp.pages <= 1;
  el("tcp-prev").disabled = tcp.page <= 1;
  el("tcp-next").disabled = tcp.page >= tcp.pages;
  el("tcp-page").max = tcp.pages;
  if (document.activeElement !== el("tcp-page")) el("tcp-page").value = tcp.page;
  el("tcp-page-count").textContent = tcp.pages;
}
function renderJob() {
  const running = active();
  el("modes").disabled = changing || running;
  el("target").disabled = changing || running;
  el("ports").disabled = mode !== "tcp" || changing || running;
  duration.trigger.disabled = changing || running;
  el("start").hidden = running;
  el("start").disabled = changing || !api;
  el("stop").hidden = !running;
  el("stop").disabled = changing || job.stage === "stopping";
  const present = job.mode === mode;
  el("trace-output").hidden = !present || mode !== "trace" || !job.hops.length;
  el("quality-output").hidden = !present || mode !== "quality" || !job.samples.length;
  el("tcp-output").hidden = !present || mode !== "tcp";
  if (!present) {
    el("diag-status").textContent = "";
    el("diag-detail").textContent = modes[mode].hint;
    return;
  }
  const labels = { running: "诊断中", stopping: "正在停止", stopped: "已停止", done: "已完成", error: "诊断失败" };
  const status = mode === "trace" && job.stage === "done" ? (job.reached ? "已到达目标" : "未确认到达目标") : labels[job.stage];
  el("diag-status").textContent = status;
  const detail = [job.target];
  if (job.ip && job.ip !== job.target) detail.push("目标 IP " + job.ip);
  if (mode === "quality" && job.interface !== undefined) detail.push(job.gateway ? "网关 " + job.gateway : "该路径无可用网关");
  if (mode === "quality" && job.samples.length) detail.push("已测 " + job.elapsed + " 秒");
  if (mode === "tcp") {
    const t = job.tcp;
    detail.push("TCP " + (t.first === t.last ? t.first : t.first + "–" + t.last));
    if (t.total > 1) detail.push("已检测 " + t.checked + " / " + t.total);
    if (job.stage === "running" && !job.ip) detail.push("正在解析目标…");
  }
  if (job.error) detail.push(job.error);
  el("diag-detail").textContent = detail.join(" · ");
  if (mode === "trace") {
    el("hops").replaceChildren(...job.hops.map(h => tr([h.hop,
      [...h.names, ...h.ips, ...h.flags].join(" · ") || "未响应", h.probes.map(p => p === "*" ? "超时" : p).join(" / ")])));
  } else if (mode === "tcp") {
    renderTcp(job.tcp);
  } else {
    el("gateway-key").hidden = !job.gateway;
    const ms = n => n == null ? "—" : n + " ms";
    el("stats").replaceChildren(...Object.entries(job.stats).map(([key, s]) =>
      tr([key === "target" ? "目标" : "网关", ms(s.mean), ms(s.jitter), s.loss + "%", s.count])));
    chart();
  }
}
function applyJob(next) {
  if (next.id < job.id) return;
  const newJob = next.id !== job.id;
  job = next;
  if (job.tcp) {
    tcpPage = job.tcp.page;
    el("tcp-connected").checked = job.tcp.connectedOnly;
  }
  if (newJob || active()) {
    setMode(job.mode);
    el("target").value = job.target;
    duration.setValue(job.duration);
    if (job.tcp) {
      const { first, last } = job.tcp;
      el("ports").value = first === last ? first : first + "-" + last;
    }
  }
  renderJob();
}
function schedulePoll() {
  clearTimeout(timer);
  if (visible() && pivot.getValue() === "net-diagnostics") timer = setTimeout(poll, active() ? 650 : 3000);
}
async function poll() {
  clearTimeout(timer);
  if (!visible() || changing) return;
  const current = ++revision;
  try {
    const next = await readJob();
    if (current === revision) applyJob(next);
  } catch (error) { if (current === revision) message("error", error.message); }
  finally { if (current === revision) schedulePoll(); }
}
async function changeJob(operation) {
  if (changing || !api) return;
  changing = true;
  revision++;
  clearTimeout(timer);
  message("error");
  renderJob();
  try { applyJob(await operation()); }
  catch (error) { message("error", error.message); }
  finally { changing = false; renderJob(); void poll(); }
}
function start() {
  const target = el("target").value.trim();
  const ports = mode === "tcp" ? el("ports").value.trim() : "";
  return changeJob(() => api.start(mode, target, Number(duration.getValue()), ports));
}
function readJob() {
  return api.status(tcpPage, el("tcp-connected").checked);
}
function goToTcpPage(pageNumber) {
  tcpPage = pageNumber;
  void poll();
}
el("tcp-connected").onchange = () => goToTcpPage(1);
el("tcp-prev").onclick = () => goToTcpPage(Math.max(1, tcpPage - 1));
el("tcp-next").onclick = () => goToTcpPage(tcpPage + 1);
el("tcp-pages").onsubmit = event => {
  event.preventDefault();
  goToTcpPage(el("tcp-page").valueAsNumber);
};
async function diagnose(ip) {
  pivot.setValue("net-diagnostics");
  tabChanged();
  if (changing || active()) {
    message("error", "请先停止当前诊断，再测量另一个目标。");
    return;
  }
  setMode("quality");
  el("target").value = ip;
  await start();
}
el("diag-form").onsubmit = event => { event.preventDefault(); void start(); };
el("stop").onclick = () => changeJob(async () => {
  await api.stop(job.id);
  return readJob();
});

el("route-form").onsubmit = async event => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button");
  button.disabled = true;
  message("route-result", "正在查询出口…");
  try {
    const r = await api.route(el("route-ip").value.trim());
    message("route-result", r.target + " · 出口网卡 " + (r.interface || "未知") + " · 源地址 " + r.source);
  } catch (error) { message("route-result", error.message); }
  finally { button.disabled = false; }
};
const openDnsEditor = bindDnsEditor(loadConfig, server => {
  if (dnsBusy) return;
  el("server").value = server;
  el("domain").focus();
  if (el("domain").value.trim()) el("dns-form").requestSubmit();
});
let dnsBusy = false;
function renderAnswers(result, container) {
  for (const row of result.rows) {
    const section = node("section");
    section.append(node("h3", row.source), node("p", [row.ms + " ms", row.server && row.server !== row.source ? row.server : "",
      row.ttl == null ? "" : "TTL " + row.ttl + " 秒"].filter(Boolean).join(" · "), "net-caption"));
    if (row.error) section.append(node("p", row.error, "net-caption"));
    for (const value of row.values) {
      const answer = node("div", null, "net-answer");
      answer.append(node("span", value));
      if (row.type !== "CNAME") answer.append(action("测连接", () => diagnose(value)));
      section.append(answer);
    }
    container.append(section);
  }
}
async function queryDns(flush) {
  if (dnsBusy || !api) return;
  dnsBusy = true;
  const form = el("dns-form");
  const args = [el("domain").value.trim(), record.getValue(), el("server").value.trim()];
  const controls = [el("dns-flush"), form.querySelector(".btn-primary"), el("domain"), record.trigger, el("server")];
  for (const control of controls) control.disabled = true;
  const results = el("dns-results");
  let cleared = false;
  try {
    if (flush) {
      let before, baselineError;
      if (args[0]) {
        message("dns-status", "正在查询清除前的结果…");
        try { before = await api.dns(...args); } catch (error) { baselineError = error.message; }
      }
      message("dns-status", "正在清除主机 DNS 缓存…");
      await api.flush_dns();
      cleared = true;
      results.replaceChildren();
      message("dns-status", "已清除主机 DNS 缓存。");
      if (!args[0]) return;
      const comparison = node("div", null, "net-dns-comparison");
      const previous = node("div"), current = node("div");
      previous.append(node("h3", "清除前")); current.append(node("h3", "清除后"));
      comparison.append(previous, current);
      results.append(comparison);
      if (before) renderAnswers(before, previous);
      else previous.append(node("p", baselineError, "net-caption"));
      message("dns-status", "已清除主机 DNS 缓存，正在重新查询…");
      renderAnswers(await api.dns(...args), current);
      message("dns-status", "已清除主机 DNS 缓存 · " + args[0] + " · " + args[1]);
    } else {
      results.replaceChildren();
      message("dns-status", "正在解析…");
      const result = await api.dns(...args);
      message("dns-status", result.domain + " · " + result.rows[0].type);
      renderAnswers(result, results);
    }
  } catch (error) { message("dns-status", (cleared ? "已清除主机 DNS 缓存，查询失败 · " : "") + error.message); }
  finally {
    dnsBusy = false;
    for (const control of controls) control.disabled = false;
  }
}
el("dns-form").onsubmit = event => { event.preventDefault(); void queryDns(false); };
el("dns-flush").onclick = () => queryDns(true);

function synchronize() {
  clearTimeout(timer);
  if (!visible()) return;
  if (!config) void loadConfig();
  if (pivot.getValue() === "net-diagnostics") void poll();
}
new MutationObserver(synchronize).observe(page, { attributes: true, attributeFilter: ["hidden"] });
new ResizeObserver(chart).observe(el("chart"));
window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", chart);
new MutationObserver(chart).observe(document.body, { attributes: true, attributeFilter: ["data-theme"] });
document.addEventListener("visibilitychange", synchronize);
whenReady(() => { api = toolbox().network; renderJob(); synchronize(); });
