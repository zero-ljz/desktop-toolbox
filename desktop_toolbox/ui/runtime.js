// Both clients expose the same tool methods to the page modules.
export const inBrowser = document.documentElement.hasAttribute("data-browser");
let requestId = 0;
if (inBrowser) {
  if (location.hash) history.replaceState(null, "", location.pathname + location.search);
  document.querySelectorAll(".host-name").forEach(el => { el.textContent = location.hostname; });
}

async function checked(response) {
  if (response.ok) return response;
  if (response.status === 401) location.replace("/app/");
  const detail = await response.json().catch(() => ({}));
  throw new Error(detail.error || "工具箱请求失败 (" + response.status + ")");
}

async function rpc(method, ...params) {
  const response = await checked(await fetch("api/rpc", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", id: ++requestId, method, params })
  }));
  const reply = await response.json();
  if (reply.error) throw new Error(reply.error.message);
  return reply.result;
}

function pickFiles(accept, multiple) {
  return new Promise(resolve => {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = accept;
    input.multiple = multiple;
    input.onchange = () => resolve([...input.files]);
    input.oncancel = () => resolve([]);
    input.click();
  });
}

async function importFiles(tool, files, language = "auto") {
  if (!files.length) return;
  if (["ocr", "removal", "speech"].includes(tool) && files.length !== 1) throw new Error("请一次选择一个文件。");
  const panel = document.createElement("div");
  panel.className = "browser-upload";
  const label = document.createElement("span");
  label.setAttribute("role", "status");
  const progress = document.createElement("progress");
  progress.setAttribute("aria-label", "上传进度");
  const cancel = document.createElement("button");
  cancel.className = "quiet";
  cancel.textContent = "取消上传";
  panel.append(label, progress, cancel);
  document.getElementById(tool).querySelector("h1").after(panel);
  const ids = [];
  try {
    for (const file of files) {
      label.textContent = "正在上传 " + file.name;
      progress.max = file.size || 1;
      progress.value = 0;
      const id = await new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open("POST", "api/uploads");
        xhr.setRequestHeader("X-File-Name", encodeURIComponent(file.name));
        xhr.responseType = "json";
        xhr.upload.onprogress = e => { progress.value = e.loaded; };
        xhr.onload = () => {
          if (xhr.status === 401) location.replace("/app/");
          if (xhr.status === 201) resolve(xhr.response.fileId);
          else reject(new Error(xhr.response?.error || "上传失败，请重试。"));
        };
        xhr.onerror = () => reject(new Error("文件上传中断，请重试。"));
        xhr.onabort = () => reject(new Error("已取消上传。"));
        cancel.onclick = () => xhr.abort();
        xhr.send(file);
      });
      ids.push(id);
    }
  } catch (error) {
    if (ids.length) await rpc("files.discard", ids).catch(() => {});
    throw error;
  } finally {
    panel.remove();
  }
  return rpc("files.import", tool, ids, language);
}

async function pasteImage() {
  if (navigator.clipboard?.read) {
    try {
      for (const item of await navigator.clipboard.read()) {
        const type = item.types.find(t => ["image/png", "image/jpeg"].includes(t));
        if (type) return new File([await item.getType(type)], type.endsWith("png") ? "截图.png" : "截图.jpg", { type });
      }
    } catch { /* The paste event remains available after permission is denied. */ }
  }
  throw new Error("请在图片区域按 Ctrl+V 或 ⌘V 粘贴截图，也可以选择图片文件。");
}

export function resultUrl(tool, key, session) {
  const url = new URL("api/results/" + tool + "/" + encodeURIComponent(key), location.href);
  if (session != null) url.searchParams.set(["media", "images"].includes(tool) ? "taskId" : "session", session);
  return url;
}

export async function downloadResult(tool, key, session) {
  const url = resultUrl(tool, key, session);
  url.searchParams.set("download", "1");
  // Check stale versions before handing a potentially large file to the download manager.
  await checked(await fetch(url, { method: "HEAD" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "";
  link.click();
  return true;
}

const browserTools = {};
function namespace(prefix) {
  return new Proxy({}, {
    get(_, name) { return (...params) => rpc(prefix + name, ...params); }
  });
}
for (const tool of ["ocr", "removal", "images", "media", "speech", "synthesis", "transfer", "disk_analyzer"]) {
  const methods = Object.create(null);
  if (["ocr", "removal", "images", "media", "speech", "transfer"].includes(tool)) {
    methods.import_files = (files, lang) => importFiles(tool, files, lang);
    const image = tool === "ocr" || tool === "removal";
    const accept = tool === "images" ? "image/png,image/jpeg,image/webp" : image ? "image/png,image/jpeg"
      : tool === "transfer" ? "" : "audio/*,video/*,.mkv,.flac,.m4a,.webm";
    const multiple = ["media", "images", "transfer"].includes(tool);
    methods[multiple ? "choose_files" : "open_file"] = async lang =>
      importFiles(tool, await pickFiles(accept, multiple), lang);
  }
  if (tool === "ocr") methods.paste = async () => importFiles(tool, [await pasteImage()]);
  if (["speech", "synthesis", "removal"].includes(tool)) methods.export = (key, session) => downloadResult(tool, key, session);
  if (tool === "media") {
    methods.open_output = (key, taskId) => downloadResult(tool, key, taskId);
    methods.preview = async (key, settings) => {
      const response = await checked(await fetch("api/preview/" + encodeURIComponent(key),
        { method: "POST", body: JSON.stringify(settings) }));
      return URL.createObjectURL(await response.blob());
    };
  }
  browserTools[tool] = Object.setPrototypeOf(methods, namespace(tool + "."));
}
const browserAPI = Object.setPrototypeOf(browserTools, namespace(""));

export function toolbox() {
  return inBrowser ? browserAPI : window.pywebview?.api;
}

export function whenReady(callback) {
  if (toolbox()) callback();
  else window.addEventListener("pywebviewready", callback, { once: true });
}

export async function copyText(text) {
  if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(text);
  const input = document.createElement("textarea");
  const focus = document.activeElement;
  input.value = text;
  input.style.position = "fixed";
  input.style.opacity = "0";
  document.body.append(input);
  try {
    input.select();
    if (!document.execCommand("copy")) throw new Error("浏览器未允许复制，请选中文字后复制。");
  } finally {
    input.remove();
    focus?.focus();
  }
}
