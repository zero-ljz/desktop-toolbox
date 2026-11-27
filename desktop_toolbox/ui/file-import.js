// Keep dropped files and links from navigating the desktop WebView.
for (const type of ["dragover", "drop"]) {
  window.addEventListener(type, event => {
    const types = event.dataTransfer.types;
    if (types.includes("Files") || types.includes("text/uri-list")) event.preventDefault();
  });
}

export function bindFileImport(page, button, receive) {
  const zone = page.querySelector("[data-file-drop]");
  const available = () => !page.hidden && !button.disabled;
  zone.addEventListener("dragover", event => {
    if (!event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = available() ? "copy" : "none";
    zone.classList.toggle("dragging", available());
  });
  zone.addEventListener("dragleave", event => {
    if (!zone.contains(event.relatedTarget)) zone.classList.remove("dragging");
  });
  zone.addEventListener("drop", () => zone.classList.remove("dragging"));
  zone.addEventListener("toolbox-files", event => {
    if (available()) receive(event.detail);
  });
  document.addEventListener("paste", event => {
    if (!available() || !event.clipboardData?.files.length) return;
    event.preventDefault();
    receive(null);
  });
  // Explorer and Finder can supply file paths only through the native clipboard.
  document.addEventListener("keydown", event => {
    if (!available() || event.isComposing || event.repeat || event.altKey || event.shiftKey) return;
    if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "v") return;
    if (event.target.isContentEditable || event.target.closest?.('textarea, input:not([type=radio], [type=checkbox], [type=range])')) return;
    event.preventDefault();
    receive(null);
  });
}
