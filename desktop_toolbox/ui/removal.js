import { toolbox, whenReady } from "./runtime.js";
import { bindFileImport } from "./file-import.js";
import { bindModelDownload } from "./model-card.js";

const page = document.getElementById("removal");
const el = id => document.getElementById("removal-" + id);
const canvas = el("mask");
const ctx = canvas.getContext("2d", { willReadFrequently: true });
const status = el("status");
const modes = el("modes").querySelectorAll("input");
const ink = "#eb3980";
let api, refreshModel, doc, stroke;
let ready = false, busy = false, selected = false;
let mode = "person";

function message(text = "") {
  el("error").textContent = text;
  el("error").hidden = !text;
}

function controls() {
  el("file").disabled = !api || busy;
  for (const input of modes) input.disabled = !doc || busy;
  el("brush-label").hidden = mode === "person";
  el("brush").disabled = !doc || busy;
  el("clear").disabled = !selected || busy;
  el("run").disabled = !ready || !selected || busy;
  el("undo").disabled = !doc?.canUndo || busy;
  el("export").disabled = !doc?.edited || busy;
  canvas.toggleAttribute("data-busy", busy);
}

function clearMask() {
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  selected = false;
  controls();
}

function show(result) {
  doc = result;
  [canvas.width, canvas.height] = doc.previewSize;
  el("image").src = doc.preview;
  el("image").hidden = canvas.hidden = false;
  el("placeholder").hidden = true;
  el("name").textContent = doc.name + " · " + doc.size.join(" × ");
  clearMask();
}

async function work(label, action) {
  if (busy || stroke) return;
  const previous = status.textContent;
  busy = true;
  el("cursor").hidden = true;
  status.textContent = label;
  message();
  controls();
  try {
    status.textContent = (await action()) ?? previous;
  } catch (error) {
    status.textContent = previous;
    await refreshModel();
    message(error.message || String(error));
  } finally {
    busy = false;
    controls();
  }
}

function point(event) {
  const rect = canvas.getBoundingClientRect();
  return {
    x: (event.clientX - rect.left) * canvas.width / rect.width,
    y: (event.clientY - rect.top) * canvas.height / rect.height,
    diameter: Number(el("brush").value) * canvas.width / rect.width,
  };
}

function pickPerson(pos) {
  if (!ready) {
    status.textContent = "请先在下方下载模型，或切换画笔手动选区。";
    return;
  }
  work("正在识别人物…", async () => {
    const url = await api.select_person(doc.version, pos.x / canvas.width, pos.y / canvas.height);
    if (!url) return "这里没有识别到人物。可以点躯干重试，或用画笔补选。";
    const layer = new Image();
    layer.src = url;
    await layer.decode();
    ctx.globalCompositeOperation = "source-over";
    ctx.drawImage(layer, 0, 0);
    selected = true;
    return "已选中人物，可继续点选、修整或消除。";
  });
}

function paint(pos) {
  ctx.globalCompositeOperation = mode === "erase" ? "destination-out" : "source-over";
  ctx.strokeStyle = ctx.fillStyle = ink;
  ctx.lineWidth = pos.diameter;
  ctx.lineCap = "round";
  ctx.beginPath();
  if (stroke.last) {
    ctx.moveTo(stroke.last.x, stroke.last.y);
    ctx.lineTo(pos.x, pos.y);
    ctx.stroke();
  } else {
    ctx.arc(pos.x, pos.y, pos.diameter / 2, 0, 2 * Math.PI);
    ctx.fill();
  }
  stroke.last = pos;
}

canvas.onpointerdown = event => {
  if (!doc || busy || stroke || event.button !== 0 || !event.isPrimary) return;
  event.preventDefault();
  const pos = point(event);
  if (mode === "person") {
    pickPerson(pos);
    return;
  }
  canvas.setPointerCapture(event.pointerId);
  stroke = { id: event.pointerId };
  paint(pos);
};

canvas.onpointermove = event => {
  if (!doc || busy || mode === "person" || !event.isPrimary) return;
  const cursor = el("cursor");
  const rect = el("stage").getBoundingClientRect();
  cursor.hidden = event.pointerType === "touch";
  cursor.style.left = (event.clientX - rect.left) + "px";
  cursor.style.top = (event.clientY - rect.top) + "px";
  cursor.style.width = cursor.style.height = el("brush").value + "px";
  if (stroke?.id === event.pointerId) paint(point(event));
};
canvas.onpointerleave = () => { el("cursor").hidden = true; };
function finishStroke(event) {
  if (stroke?.id !== event.pointerId) return;
  stroke = null;
  ctx.globalCompositeOperation = "source-over";
  selected = true;
  if (mode === "erase") {
    const pixels = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
    selected = false;
    for (let i = 3; i < pixels.length; i += 4) {
      if (pixels[i] >= 128) { selected = true; break; }
    }
  }
  status.textContent = selected ? "选区已更新" : "选区已清空";
  controls();
}
canvas.onpointerup = canvas.onpointercancel = canvas.onlostpointercapture = finishStroke;

async function initialize() {
  api = toolbox().removal;
  const { size } = await api.configuration();
  refreshModel = bindModelDownload(page.querySelector(".model-card"), api, size, state => {
    ready = state.ready;
    controls();
  }, message);
  const openImage = action => work("正在打开图片…", async () => {
    const result = await action();
    if (!result) return;
    show(result);
    return "请点选人物，或用画笔涂抹物体。";
  });
  el("file").onclick = () => openImage(() => api.open_file());
  bindFileImport(page, el("file"), paths => openImage(() => api.import_files(paths)));
  el("modes").onchange = event => {
    mode = event.target.value;
    el("cursor").hidden = true;
    controls();
  };
  el("brush").oninput = event => {
    el("brush-label").querySelector("output").textContent = event.target.value + " px";
  };
  el("clear").onclick = () => {
    clearMask();
    status.textContent = "选区已清空";
  };
  el("run").onclick = () => work("正在消除选区…", async () => {
    show(await api.remove(doc.version, canvas.toDataURL("image/png")));
    return "消除完成，可继续编辑或导出。";
  });
  el("undo").onclick = () => work("正在撤销…", async () => {
    show(await api.undo(doc.version));
    return "已撤销上一次消除";
  });
  el("export").onclick = () => work("正在导出…", async () => {
    if (await api.export(doc.version)) return "已导出原尺寸 PNG";
  });
  async function restore() {
    if (page.hidden || busy || stroke) return;
    try {
      const latest = await api.current_document(doc?.version ?? 0);
      if (latest && latest.version > (doc?.version ?? 0) && !busy && !stroke) show(latest);
    } catch (error) {
      message(error.message || String(error));
    }
  }
  new MutationObserver(restore).observe(page, { attributes: true, attributeFilter: ["hidden"] });
  await Promise.all([refreshModel(), restore()]);
}

function start() {
  initialize().catch(error => message("图片消除工具初始化失败。" + (error.message || error)));
}
whenReady(start);
