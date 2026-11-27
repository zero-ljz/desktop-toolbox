export async function copyText(text) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return;
    } catch { /* Try the selection-based copy available in WebViews and LAN HTTP. */ }
  }
  const input = document.createElement("textarea");
  const focus = document.activeElement;
  input.value = text;
  input.readOnly = true;
  input.className = "clipboard-helper";
  document.body.append(input);
  try {
    input.focus({ preventScroll: true });
    input.select();
    input.setSelectionRange(0, input.value.length);
    if (!document.execCommand("copy")) throw new Error("请选中文字后复制。");
  } finally {
    input.remove();
    focus?.focus({ preventScroll: true });
  }
}
