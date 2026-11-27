import { bindFileImport } from "./file-import.js";
import { inBrowser, toolbox } from "./runtime.js";

export function initializeFileOwners() {
  const element = name => document.getElementById("file-owner-" + name);
  const panel = element("panel"), open = element("open"), pick = element("pick");
  const path = element("path"), query = element("query"), status = element("status");
  const table = element("table"), rows = element("rows");
  let generation = 0;
  let pickedPath = null;

  function reset() {
    ++generation;
    rows.replaceChildren();
    table.hidden = true;
    status.textContent = "";
    query.textContent = "查询";
    query.disabled = !path.value;
  }

  async function read() {
    reset();
    if (!path.value) return;
    const request = generation;
    query.disabled = true;
    status.textContent = "正在查询使用此文件的进程…";
    try {
      const owners = await toolbox().file_owners(pickedPath ?? path.value);
      if (generation !== request) return;
      for (const owner of owners) {
        const row = rows.insertRow();
        row.insertCell().textContent = owner.name;
        row.insertCell().textContent = owner.pid;
      }
      table.hidden = !owners.length;
      status.textContent = owners.length ? "当前可见的进程：" + owners.length + " 个"
        : "当前权限下未发现使用此文件的进程。";
    } catch (error) {
      if (generation === request) status.textContent = error.message || "查询失败，请重试。";
    } finally {
      if (generation === request) {
        query.disabled = false;
        query.textContent = "重新查询";
      }
    }
  }

  async function select(files) {
    const request = generation;
    try {
      if (files && (files.length !== 1 || !files[0])) throw new Error("请从文件管理器拖入单个文件。");
      const selected = files ? files[0] : await toolbox().pick_file_for_lookup(files === null);
      if (request !== generation) return;
      if (selected) {
        pickedPath = selected;
        path.value = selected;
        await read();
      }
    } catch (error) {
      if (request !== generation) return;
      reset();
      status.textContent = error.message || "无法读取所选文件。";
    }
  }

  if (inBrowser) {
    path.placeholder = "输入工具箱主机上的文件绝对路径";
  } else {
    pick.onclick = () => select();
    bindFileImport(panel, pick, select);
  }
  path.oninput = () => {
    pickedPath = null;
    reset();
  };
  element("form").onsubmit = event => {
    event.preventDefault();
    if (!query.disabled) read();
  };
  open.disabled = false;
  open.onclick = () => {
    panel.hidden = false;
    open.setAttribute("aria-expanded", "true");
    (inBrowser ? path : pick).focus();
  };
  element("close").onclick = () => {
    pickedPath = null;
    path.value = "";
    reset();
    panel.hidden = true;
    open.setAttribute("aria-expanded", "false");
    open.focus();
  };
}
