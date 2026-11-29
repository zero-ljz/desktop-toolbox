import { inBrowser, toolbox, whenReady } from "./runtime.js";
import { copyText } from "./transfer-client/clipboard.js";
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
  let detectedIp = "", detectedUrl = "";

  function fillDetectedUrl() {
    const input = el("public-url");
    if (shared || !detectedIp || (input.value && input.value !== detectedUrl)) return;
    const port = el("port").valueAsNumber;
    if (!Number.isInteger(port) || port < 1 || port > 65535) {
      input.value = detectedUrl = "";
      el("ip-result").textContent = `检测到 ${detectedIp}。设置固定端口后可预填对外网址。`;
      return;
    }
    detectedUrl = `http://${detectedIp}${port === 80 ? "" : `:${port}`}`;
    input.value = detectedUrl;
    el("ip-result").textContent = `检测到 ${detectedIp}，已预填对外网址。`;
  }

  async function update(action) {
    if (busy) return;
    busy = true;
    el("open").disabled = el("share").disabled = true;
    el("error").hidden = true;
    try {
      const state = await action();
      shared = Boolean(state.lan);
      const previous = el("address").value;
      const descriptions = { "127.0.0.1": "仅本机", "0.0.0.0": "所有网卡" };
      el("address").replaceChildren(...state.addresses.map(ip => new Option(
        descriptions[ip] ? `${ip}（${descriptions[ip]}）` : ip, ip
      )));
      if (state.addresses.includes(previous)) el("address").value = previous;
      el("address").disabled = el("port").disabled = el("public-url").disabled = shared;
      el("share").textContent = shared ? "停止 Web 服务" : "启动 Web 服务";
      el("share-details").hidden = !shared;
      el("link").value = state.link;
      el("copy-note").textContent = "";
      if (shared) el("qr").src = state.qr;
      else el("qr").removeAttribute("src");
      fillDetectedUrl();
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
  el("port").addEventListener("input", fillDetectedUrl);
  el("detect-ip").onclick = async () => {
    el("detect-ip").disabled = true;
    el("ip-result").textContent = "正在检测公网 IPv4…";
    try {
      detectedIp = await browser.detect_public_ip();
      el("ip-result").textContent = `检测到 ${detectedIp}。`;
      fillDetectedUrl();
    } catch (error) {
      el("ip-result").textContent = error.message || "无法检测公网 IPv4。";
    } finally {
      el("detect-ip").disabled = false;
    }
  };
  el("share").onclick = () => {
    if (shared) return update(() => browser.stop());
    const port = el("port");
    const publicUrl = el("public-url");
    if (!port.reportValidity() || !publicUrl.reportValidity()) return;
    update(() => browser.share(el("address").value, port.value === "" ? 0 : port.valueAsNumber, publicUrl.value));
  };
  el("copy").onclick = async () => {
    try {
      await copyText(el("link").value);
      el("copy-note").textContent = "已复制";
    } catch {
      el("link").select();
      el("copy-note").textContent = "请手动复制链接";
    }
  };
  const page = document.getElementById("settings");
  const visit = () => { if (!page.hidden) update(() => browser.status()); };
  new MutationObserver(visit).observe(page, { attributes: true, attributeFilter: ["hidden"] });
  visit();
}
