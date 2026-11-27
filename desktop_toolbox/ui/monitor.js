import { toolbox, whenReady } from "./runtime.js";
import { bytes } from "./format-size.js";
import { loadAverage, renderDetails } from "./monitor-details.js";
import { createProcessRanking } from "./monitor-processes.js";
import { initializeFileOwners } from "./monitor-file-owners.js";
import { initializePorts } from "./monitor-ports.js";

const element = name => document.getElementById("monitor-" + name);
const page = document.getElementById("monitor");
const canvas = element("chart");
const pause = element("pause");
const interval = 2000;
const windowMs = 60000;
const series = [];
let latest;
let previous;
let view = "system";
let paused = false;
let busy = false;
let timer;
let generation = 0;

function metric(name, icon, color) {
  const card = document.createElement("section");
  card.className = "monitor-panel monitor-metric " + color;
  card.innerHTML = '<h2><span class="icon" aria-hidden="true"></span><span></span></h2>' +
    '<div class="monitor-value"><strong>—</strong><small>%</small></div>' +
    '<div class="monitor-meter" aria-hidden="true"><i></i></div><p>等待读数</p>';
  card.querySelector(".icon").dataset.icon = icon;
  card.querySelector("h2 > :last-child").textContent = name;
  element("metrics").append(card);
  return (percent, hint) => {
    card.querySelector("strong").textContent = Number.isFinite(percent) ? percent.toFixed(1) : "—";
    card.querySelector("small").hidden = !Number.isFinite(percent);
    card.querySelector("i").style.width = (percent ?? 0) + "%";
    card.querySelector("p").textContent = hint;
  };
}

const cpu = metric("CPU 使用率", "developer-board", "cpu");
const memory = metric("内存占用", "ram", "memory");
const disk = metric("系统卷占用", "hard-drive", "disk");

const ranking = createProcessRanking(() => {
  clearTimeout(timer);
  sample();
}, () => paused);

function metricAction(color, text, label, action) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "monitor-analyze";
  button.textContent = text;
  button.setAttribute("aria-label", label);
  button.onclick = () => action(button);
  element("metrics").querySelector("." + color + " h2").append(button);
  return button;
}
for (const [key, label] of [["cpu", "CPU"], ["memory", "内存"]]) {
  const button = metricAction(key, "排行 ›", "查看" + label + "进程排行", trigger => ranking.show(key, trigger));
  button.setAttribute("aria-controls", "process-panel");
  button.setAttribute("aria-expanded", "false");
}
metricAction("disk", "分析 ›", "打开磁盘空间分析器",
  () => document.querySelector('.sidebar-item[aria-controls="storage"]').click());

function drawChart() {
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (!width || !height) return;
  const scale = window.devicePixelRatio || 1;
  if (canvas.width !== Math.round(width * scale)) canvas.width = Math.round(width * scale);
  if (canvas.height !== Math.round(height * scale)) canvas.height = Math.round(height * scale);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(scale, 0, 0, scale, 0, 0);
  ctx.clearRect(0, 0, width, height);
  ctx.lineWidth = 1;
  ctx.strokeStyle = "#ffffff25";
  ctx.setLineDash([3, 5]);
  ctx.beginPath();
  for (const fraction of [0, 0.25, 0.5, 0.75, 1]) {
    const y = 4 + fraction * (height - 8);
    ctx.moveTo(0, y);
    ctx.lineTo(width, y);
  }
  ctx.stroke();
  ctx.setLineDash([]);
  if (!series.length) return;
  const end = series.at(-1).time;
  const age = end - series[0].time;
  const span = [10000, 30000, windowMs].find(ms => ms >= age) ?? windowMs;
  element("start").textContent = span / 1000 + " 秒前";
  element("mid").textContent = span / 2000 + " 秒前";
  const palette = getComputedStyle(page);
  for (const field of ["cpu", "memory"]) {
    const color = palette.getPropertyValue("--line-" + field).trim();
    let last;
    let startX;
    let line = new Path2D();
    const fill = ctx.createLinearGradient(0, 0, 0, height);
    fill.addColorStop(0, color + "32");
    fill.addColorStop(1, color + "02");
    function finishLine() {
      if (!last) return;
      const area = new Path2D(line);
      area.lineTo(last.x, height);
      area.lineTo(startX, height);
      area.closePath();
      ctx.fillStyle = fill;
      ctx.fill(area);
      ctx.strokeStyle = color;
      ctx.stroke(line);
      line = new Path2D();
      last = null;
    }
    ctx.lineJoin = "round";
    ctx.lineWidth = 2;
    for (const point of series) {
      if (!point.continuous) finishLine();
      if (!Number.isFinite(point[field])) {
        finishLine();
        continue;
      }
      const x = width - 4 - (end - point.time) / span * (width - 8);
      const y = 4 + (100 - point[field]) / 100 * (height - 8);
      if (last) line.lineTo(x, y);
      else {
        startX = x;
        line.moveTo(x, y);
      }
      last = { x, y };
    }
    if (last) {
      const { x, y } = last;
      finishLine();
      ctx.beginPath();
      ctx.arc(x, y, 3, 0, 2 * Math.PI);
      ctx.fillStyle = color;
      ctx.fill();
    }
  }
}

function rate(key, data, elapsed) {
  const current = data.network?.[key], last = previous?.network?.[key];
  if (!Number.isFinite(current) || !Number.isFinite(last) || elapsed <= 0 || current < last) return "—";
  return bytes((current - last) / elapsed) + "/s";
}

function uptime(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "—";
  const minutes = Math.floor(seconds / 60);
  const hours = Math.floor(minutes / 60);
  return hours >= 24 ? Math.floor(hours / 24) + " 天 " + hours % 24 + " 时" : hours + " 时 " + minutes % 60 + " 分";
}

function render(data) {
  const time = performance.now();
  const elapsed = (time - (previous?.time ?? time)) / 1000;
  if (elapsed > interval * 3 / 1000) previous = null;
  latest = data;
  const os = data.os === "Darwin" ? "macOS" : data.os;
  element("host").textContent = [data.node, os, data.processor || data.machine].filter(Boolean).join("  /  ");
  element("time").textContent = data.current_time.split(" ")[1];
  cpu(data.cpu_usage, (data.cpu_cores ?? "—") + " 核心 · " + (data.cpu_threads ?? "—") + " 线程");
  memory(data.memory?.percent, data.memory ? bytes(data.memory.available) + " 可用 / " + bytes(data.memory.total) : "内存读数不可用");
  disk(data.disk?.percent, data.disk ? "已用 " + bytes(data.disk.used) + " · 可用 " + bytes(data.disk.free) : "磁盘读数不可用");
  element("recv").textContent = rate("bytes_recv", data, elapsed);
  element("sent").textContent = rate("bytes_sent", data, elapsed);
  element("recv-total").textContent = "累计 " + bytes(data.network?.bytes_recv);
  element("sent-total").textContent = "累计 " + bytes(data.network?.bytes_sent);
  element("tcp4").textContent = data.tcp4_connection_count ?? "—";
  element("tcp6").textContent = data.tcp6_connection_count ?? "—";
  element("processes").textContent = data.process_count ?? "—";
  element("uptime").textContent = uptime(data.boot_time == null ? null : data.timestamp - data.boot_time);
  element("load").textContent = loadAverage(data.load_avg);
  while (series.length && time - series[0].time > windowMs) series.shift();
  series.push({ time, cpu: data.cpu_usage, memory: data.memory?.percent, continuous: !!previous });
  previous = { time, network: data.network };
  drawChart();
  renderDetails(view, data);
}

function active() {
  return !page.hidden && !document.hidden && !paused && toolbox();
}

function status(text, state) {
  const badge = element("state");
  if (badge.textContent !== text) badge.textContent = text;
  badge.dataset.state = state;
}

async function sample() {
  if (!active() || busy) return;
  busy = true;
  const started = performance.now();
  const request = generation;
  try {
    const { processes, ...data } = await toolbox().system_snapshot(ranking.open);
    if (request === generation && active()) {
      render(data);
      if (ranking.open && processes !== undefined) ranking.update(processes);
      status("实时采样", "live");
    }
  } catch {
    if (request === generation) {
      previous = null;
      if (ranking.open) ranking.update(null);
      status("采样失败 · 正在重试", "error");
    }
  } finally {
    busy = false;
    if (active()) {
      const delay = request === generation ? Math.max(200, interval - (performance.now() - started)) : 0;
      timer = setTimeout(sample, delay);
    }
  }
}

function synchronize() {
  clearTimeout(timer);
  generation++;
  previous = null;
  if (!active()) return;
  status("读取中", "waiting");
  sample();
}

page.querySelector(".monitor-tabs").addEventListener("change", event => {
  view = event.target.value;
  if (latest) renderDetails(view, latest);
});
pause.addEventListener("click", () => {
  paused = !paused;
  pause.firstElementChild.dataset.icon = paused ? "play" : "pause";
  pause.lastElementChild.textContent = paused ? "继续" : "暂停";
  if (paused) status("已暂停", "paused");
  ranking.render();
  synchronize();
});

function initialize() {
  initializePorts(ranking);
  initializeFileOwners();
  pause.disabled = false;
  new MutationObserver(synchronize).observe(page, { attributes: true, attributeFilter: ["hidden"] });
  new ResizeObserver(drawChart).observe(canvas);
  document.addEventListener("visibilitychange", synchronize);
  synchronize();
}

whenReady(initialize);
