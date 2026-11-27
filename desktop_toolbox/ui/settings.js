const group = document.getElementById("theme-options");
const options = [...group.querySelectorAll("input")];
const error = document.getElementById("theme-error");
let saved = "system";

function applyTheme(theme) {
  document.body.dataset.theme = theme;
  document.documentElement.style.colorScheme = theme === "system" ? "light dark" : theme;
  for (const option of options) option.checked = option.value === theme;
}

function disableOptions(disabled) {
  for (const option of options) option.disabled = disabled;
}

async function initialize() {
  const api = window.pywebview.api;
  try {
    saved = await api.get_theme();
    applyTheme(saved);
  } catch {
    error.textContent = "无法读取主题设置。可重新选择主题。";
    error.hidden = false;
  }
  disableOptions(false);
  group.addEventListener("change", async event => {
    const theme = event.target.value;
    disableOptions(true);
    error.hidden = true;
    applyTheme(theme);
    try {
      await api.set_theme(theme);
      saved = theme;
    } catch {
      applyTheme(saved);
      error.textContent = "保存主题失败，请重试。";
      error.hidden = false;
    } finally {
      disableOptions(false);
      if (document.activeElement === document.body) group.querySelector(":checked").focus();
    }
  });
}

if (window.pywebview?.api) initialize();
else window.addEventListener("pywebviewready", initialize, { once: true });
