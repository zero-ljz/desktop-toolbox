import { inBrowser, toolbox, whenReady } from "./runtime.js";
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
  const api = toolbox();
  if (!inBrowser) setupBrowser(api.browser);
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

whenReady(initialize);

async function setupBrowser(browser) {
  const el = id => document.getElementById("browser-" + id);
  let shared = false, busy = false;
  async function update(action) {
    if (busy) return;
    busy = true;
    el("open").disabled = el("share").disabled = true;
    el("error").hidden = true;
    try {
      const state = await action();
      shared = Boolean(state.lan);
      const previous = el("address").value;
      el("address").replaceChildren(...state.addresses.map(ip => new Option(ip, ip)));
      if (state.addresses.includes(previous)) el("address").value = previous;
      el("address").disabled = shared;
      el("share").textContent = shared ? "关闭局域网访问" : "允许局域网访问";
      el("pairing").hidden = !shared;
      el("link").textContent = state.lan;
      el("code").textContent = state.code;
      if (shared) el("qr").src = state.qr;
      else el("qr").removeAttribute("src");
    } catch (error) {
      el("error").textContent = error.message;
      el("error").hidden = false;
    } finally {
      busy = false;
      el("open").disabled = false;
      el("share").disabled = !shared && !el("address").value;
    }
  }
  el("open").onclick = () => update(() => browser.open_local());
  el("share").onclick = () => update(() => shared ? browser.stop() : browser.share(el("address").value));
  const page = document.getElementById("settings");
  const visit = () => { if (!page.hidden) update(() => browser.status()); };
  new MutationObserver(visit).observe(page, { attributes: true, attributeFilter: ["hidden"] });
  visit();
}
