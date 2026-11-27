import { inBrowser } from "./runtime.js";

// Keep dropped files and links from navigating the desktop WebView.
for (const type of ["dragover", "drop"]) {
  window.addEventListener(type, event => {
    const types = event.dataTransfer.types;
    if (types.includes("Files") || types.includes("text/uri-list")) event.preventDefault();
  });
}

export function bindFileImport(page, button, receive, receiveText) {
  const zone = page.querySelector("[data-file-drop]");
  const available = () => !page.closest("[hidden]") && !button.disabled;
  zone.addEventListener("dragover", event => {
    if (!event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = available() ? "copy" : "none";
    zone.classList.toggle("dragging", available());
  });
  zone.addEventListener("dragleave", event => {
    if (!zone.contains(event.relatedTarget)) zone.classList.remove("dragging");
  });
  zone.addEventListener("drop", event => {
    zone.classList.remove("dragging");
    if (inBrowser && available() && event.dataTransfer.files.length) receive([...event.dataTransfer.files]);
  });
  zone.addEventListener("toolbox-files", event => {
    if (available()) receive(event.detail);
  });
  document.addEventListener("paste", event => {
    if (!available()) return;
    if (event.clipboardData?.files.length) {
      event.preventDefault();
      receive(inBrowser ? [...event.clipboardData.files] : null);
    } else if (receiveText && !event.target.closest?.("textarea, input, [contenteditable=true]")) {
      const text = event.clipboardData?.getData("text/plain");
      if (text) {
        event.preventDefault();
        receiveText(text);
      }
    }
  });
  if (inBrowser) return;
  // Explorer and Finder can supply file paths only through the native clipboard.
  document.addEventListener("keydown", async event => {
    if (!available() || event.isComposing || event.repeat || event.altKey || event.shiftKey) return;
    if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "v") return;
    if (event.target.isContentEditable || event.target.closest?.('textarea, input:not([type=radio], [type=checkbox], [type=range])')) return;
    event.preventDefault();
    if (receiveText) {
      const text = await navigator.clipboard?.readText?.().catch(() => "");
      if (text && /https?:\/\//i.test(text)) {
        receiveText(text);
        return;
      }
    }
    receive(null);
  });
}
