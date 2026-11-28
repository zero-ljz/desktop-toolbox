import { copyText } from "./runtime.js";

const platformNames = {
  any: "", "darwin-arm64": "macOS ARM64", "win32-x64": "Windows x64",
  "linux-arm64": "Linux ARM64", "linux-x64": "Linux x64"
};

export function platformLabel(platform) {
  return platformNames[platform] ?? platform;
}

export function bindComponentFiles(row, api, id) {
  const toggle = row.querySelector(".component-details");
  const panel = row.querySelector(".component-files");
  const feedback = panel.querySelector(".component-feedback");
  const copyPath = panel.querySelector(".component-copy-path");
  const open = panel.querySelector(".component-open");
  panel.id = "component-files-" + id;
  toggle.setAttribute("aria-controls", panel.id);
  let loaded = false;

  async function copy(value, message) {
    try {
      await copyText(value);
      feedback.textContent = message;
    } catch (error) {
      feedback.textContent = error.message;
    }
  }

  function showFiles({ directory, files }) {
    panel.querySelector(".component-path").textContent = directory;
    copyPath.onclick = () => copy(directory, "已复制保存路径。");
    const sources = panel.querySelector(".component-sources");
    const mixedPlatforms = new Set(files.map(file => file.platform)).size > 1;
    for (const file of files) {
      const entry = document.createElement("li");
      const link = document.createElement("a");
      link.href = file.url;
      link.textContent = file.sourceName;
      link.title = file.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "quiet";
      button.textContent = "复制地址";
      button.setAttribute("aria-label", "复制 " + file.sourceName + " 下载地址");
      button.onclick = () => copy(file.url, "已复制 " + file.sourceName + " 下载地址。");
      entry.append(link);
      const platform = platformLabel(file.platform);
      if (mixedPlatforms && platform) {
        const label = document.createElement("span");
        label.className = "setting-desc";
        label.textContent = platform;
        entry.append(label);
      }
      entry.append(button);
      if (file.sourceName !== file.name) {
        const note = document.createElement("span");
        note.className = "setting-desc";
        note.textContent = "解压后保存为 " + file.name;
        entry.append(note);
      }
      sources.append(entry);
    }
    if (!files.length) panel.querySelector(".component-manual").textContent = "当前平台没有可下载的文件。";
  }

  open.onclick = async () => {
    try {
      await api.open_location(id);
      feedback.textContent = "";
    } catch (error) {
      feedback.textContent = error.message || "无法打开文件位置。";
    }
  };
  toggle.onclick = async () => {
    panel.hidden = !panel.hidden;
    toggle.setAttribute("aria-expanded", String(!panel.hidden));
    feedback.textContent = "";
    if (panel.hidden || loaded) return;
    toggle.disabled = copyPath.disabled = open.disabled = true;
    try {
      showFiles(await api.details(id));
      loaded = true;
    } catch (error) {
      feedback.textContent = error.message || "读取文件详情失败，请重新展开。";
    } finally {
      toggle.disabled = false;
      copyPath.disabled = open.disabled = !loaded;
    }
  };
}
