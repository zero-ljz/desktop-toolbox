import { copyText, inBrowser, toolbox, whenReady } from "./runtime.js";
import { bytes } from "./format-size.js";

const page = document.getElementById("storage");
const el = id => document.getElementById("storage-" + id);
const stages = { scanning: "扫描中", done: "扫描完成", stopped: "已停止 · 部分结果", failed: "扫描失败" };
const palette = ["#306b84", "#50755e", "#676592", "#97674e", "#447b77", "#616e91", "#7e674e"];
const number = new Intl.NumberFormat("zh-CN");
let api, data, selected, timer;
let revision = 0, folder = 1, pageIndex = 0, generation = 0;
let mode = "directory", kind = "all", choosing = true, busy = false;

const filter = DesktopUIKit.createSelect({
  id: "storage-kind", value: "all",
  options: [
    { value: "all", label: "全部类型" }, { value: "video", label: "视频" },
    { value: "archive", label: "压缩包与镜像" }, { value: "model", label: "模型文件" },
    { value: "other", label: "其他文件" }
  ],
  onChange: value => { kind = value; browse(folder); }
});
filter.trigger.setAttribute("aria-label", "文件类型");
el("filter").append(filter);

function message(text = "") {
  el("error").textContent = text;
  el("error").hidden = !text;
}

function controls() {
  const scanning = data?.stage === "scanning";
  for (const button of el("sources").querySelectorAll("button")) button.disabled = !api || busy || scanning;
  el("sources").hidden = !choosing;
  el("actions").hidden = !data;
  el("stop").hidden = !scanning;
  el("stop").disabled = busy;
  el("again").hidden = scanning;
  el("again").disabled = busy;
  el("change").disabled = busy || scanning;
  el("change").setAttribute("aria-expanded", String(choosing));
  el("reveal").disabled = busy || !data;
}

async function refresh() {
  clearTimeout(timer);
  const request = ++generation;
  if (!api || busy || page.hidden) return;
  try {
    const next = await api.view(revision, folder, mode, kind, pageIndex);
    if (request !== generation || page.hidden || next.stage === "idle") return;
    if (revision !== next.revision) { selected = null; choosing = false; }
    data = next;
    revision = data.revision;
    folder = data.trail.at(-1).id;
    pageIndex = data.page;
    render();
  } catch (error) {
    if (request === generation) {
      message(error.message || String(error));
      if (!data) {
        choosing = true;
        controls();
      }
    }
  } finally {
    if (request === generation && !page.hidden) timer = setTimeout(refresh, data?.stage === "scanning" ? 700 : 2200);
  }
}

function browse(id, targetPage = 0) {
  folder = id;
  selected = null;
  pageIndex = targetPage;
  message();
  refresh();
}

async function act(action) {
  if (busy) return;
  busy = true;
  generation++;
  clearTimeout(timer);
  message();
  controls();
  try { await action(); }
  catch (error) { message(error.message || String(error)); }
  finally {
    busy = false;
    controls();
    await refresh();
  }
}

async function start(source) {
  let next;
  if (inBrowser && source === "folder") {
    const path = window.prompt("输入工具箱主机上的文件夹绝对路径");
    if (!path) return;
    next = await api.start(source, path);
  } else {
    next = await api.start(source);
  }
  if (next == null) return;
  revision = next;
  choosing = false;
  data = null;
  folder = 1;
  pageIndex = 0;
  selected = null;
  mode = "directory";
  page.querySelector('input[value="directory"]').checked = true;
  kind = "all";
  filter.setValue(kind);
}

function itemButton(item, className) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.dataset.item = item.id;
  button.title = (item.relative || item.name) + " · 磁盘占用 " + bytes(item.size) + " · 逻辑大小 " + bytes(item.logical);
  button.setAttribute("aria-label", (item.kind === "folder" ? "进入 " : "选择 ") + button.title);
  const rank = data.tiles.findIndex(tile => tile.id === item.id);
  button.style.setProperty("--tile-color", rank >= 0 ? palette[rank % palette.length] : "#71808a");
  button.onclick = () => {
    if (item.kind === "folder") {
      browse(item.id);
    } else {
      selected = item;
      if (className === "storage-tile" && pageIndex !== 0) {
        pageIndex = 0;
        refresh();
      }
      selection();
    }
  };
  return button;
}

function selection() {
  for (const node of page.querySelectorAll("[data-item]")) {
    node.classList.toggle("is-selected", node.dataset.item === String(selected?.id));
  }
  const tail = data.trail.slice(1).map(entry => entry.name);
  if (selected) tail.push(selected.relative || selected.name);
  const separator = data.root.includes("\\") ? "\\" : "/";
  const path = tail.length ? data.root.replace(/[\\/]$/, "") + separator + tail.join(separator) : data.root;
  el("selected").textContent = path;
  el("selected").title = path;
}

function drawMap() {
  const map = el("map");
  const width = map.clientWidth, height = map.clientHeight;
  if (!data || !width || !height) return;
  const focused = map.contains(document.activeElement) ? document.activeElement.dataset.item : null;
  map.replaceChildren();
  const items = data.tiles.filter(item => item.size > 0);
  if (!items.length) {
    map.textContent = data.stage === "scanning" ? "等待读取文件大小…" : "当前范围没有占用空间的文件";
    selection();
    return;
  }
  const rest = data.size - items.reduce((sum, item) => sum + item.size, 0);
  if (rest > 0) items.push({ name: "其余 " + (data.count - data.tiles.length) + " 项", size: rest });
  items.sort((a, b) => b.size - a.size);

  // Bisect by weight along the longest edge to keep large tiles legible.
  function layout(group, total, x, y, w, h) {
    if (group.length > 1) {
      let cut = 1, sum = group[0].size;
      while (cut < group.length - 1 && Math.abs(sum + group[cut].size - total / 2) < Math.abs(sum - total / 2)) {
        sum += group[cut++].size;
      }
      const fraction = sum / total;
      const splitX = w >= h;
      const dx = splitX ? w * fraction : 0, dy = splitX ? 0 : h * fraction;
      layout(group.slice(0, cut), sum, x, y, splitX ? dx : w, splitX ? h : dy);
      layout(group.slice(cut), total - sum, x + dx, y + dy, w - dx, h - dy);
      return;
    }
    const item = group[0];
    const tile = item.id ? itemButton(item, "storage-tile") : document.createElement("div");
    tile.className = "storage-tile";
    tile.style.left = x + "px";
    tile.style.top = y + "px";
    tile.style.width = w + "px";
    tile.style.height = h + "px";
    if (w > 48 && h > 24) {
      const label = document.createElement("strong");
      label.textContent = item.name;
      tile.append(label);
      if (h > 44) {
        const size = document.createElement("small");
        size.textContent = bytes(item.size);
        tile.append(size);
      }
    }
    if (!item.id) tile.title = item.name + " · " + bytes(item.size);
    map.append(tile);
  }
  layout(items, data.size, 0, 0, width, height);
  if (focused) map.querySelector('[data-item="' + focused + '"]')?.focus({ preventScroll: true });
  selection();
}

function renderRows() {
  const list = el("rows");
  const rows = data.items.map(item => {
    const row = document.createElement("li");
    const button = itemButton(item, "storage-row");
    const dot = document.createElement("i");
    const title = document.createElement("span");
    const name = document.createElement("strong");
    const size = document.createElement("span");
    name.textContent = item.name;
    title.append(name);
    if (item.relative && item.relative !== item.name) {
      const path = document.createElement("small");
      path.textContent = item.relative;
      title.append(path);
    }
    size.textContent = bytes(item.size);
    button.append(dot, title, size);
    const arrow = document.createElement("span");
    arrow.textContent = item.kind === "folder" ? "›" : "";
    arrow.setAttribute("aria-hidden", "true");
    button.append(arrow);
    row.append(button);
    return row;
  });
  const focused = list.contains(document.activeElement) ? document.activeElement.dataset.item : null;
  list.replaceChildren(...rows);
  if (!rows.length) {
    const empty = document.createElement("li");
    empty.className = "storage-empty";
    empty.textContent = data.stage === "scanning" ? "正在查找项目…" : "当前范围没有匹配项目";
    list.append(empty);
  }
  if (focused) list.querySelector('[data-item="' + focused + '"]')?.focus({ preventScroll: true });
  el("pagination").hidden = data.pages === 1;
  el("page").textContent = (pageIndex + 1) + " / " + data.pages;
  el("prev").disabled = pageIndex === 0;
  el("next").disabled = pageIndex + 1 >= data.pages;
}

function render() {
  controls();
  el("result").hidden = false;
  el("root").textContent = data.root;
  const state = el("state");
  if (state.textContent !== stages[data.stage]) state.textContent = stages[data.stage];
  state.dataset.stage = data.stage;
  el("bytes").textContent = bytes(data.bytes);
  el("logical").textContent = "文件逻辑大小 " + bytes(data.logical);
  el("volume").textContent = data.volume ? "所在卷已用 " + bytes(data.volume.used) + " / 总容量 " + bytes(data.volume.total) : "";
  for (const key of ["files", "folders", "skipped"]) el(key).textContent = number.format(data[key]);
  if (data.error) message(data.error);
  const crumbs = data.trail.map((entry, i) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "quiet";
    button.textContent = entry.name;
    if (i === data.trail.length - 1) button.setAttribute("aria-current", "location");
    button.onclick = () => browse(entry.id);
    return button;
  });
  el("trail").replaceChildren(...crumbs);
  el("scope").textContent = mode === "files" ? "最多 100 个文件" : bytes(data.size);
  el("count").textContent = number.format(data.count) + " 项";
  el("filter").hidden = mode !== "files";
  renderRows();
  drawMap();
}

el("sources").onclick = event => {
  const source = event.target.closest("[data-source]")?.dataset.source;
  if (source) act(() => start(source));
};
el("stop").onclick = () => act(() => api.stop(revision));
el("again").onclick = () => act(() => start("again"));
el("change").onclick = () => { choosing = !choosing; controls(); };
if (inBrowser) el("reveal").textContent = "复制主机路径";
el("reveal").onclick = () => act(() => inBrowser ? copyText(el("selected").textContent) : api.reveal(revision, selected?.id ?? folder));
el("modes").onchange = event => { mode = event.target.value; browse(folder); };
el("prev").onclick = () => browse(folder, pageIndex - 1);
el("next").onclick = () => browse(folder, pageIndex + 1);

function highlight(event) {
  const id = event.target.closest("[data-item]")?.dataset.item;
  for (const node of page.querySelectorAll("[data-item]")) node.classList.toggle("is-linked", node.dataset.item === id);
}
page.querySelector(".storage-grid").addEventListener("mouseover", highlight);
page.querySelector(".storage-grid").addEventListener("mouseleave", highlight);

function initialize() {
  api = toolbox().disk_analyzer;
  controls();
  new ResizeObserver(drawMap).observe(el("map"));
  new MutationObserver(() => {
    if (page.hidden) filter.close();
    refresh();
  }).observe(page, { attributes: true, attributeFilter: ["hidden"] });
  refresh();
}
whenReady(initialize);
