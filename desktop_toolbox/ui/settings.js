import { inBrowser, toolbox, whenReady } from "./runtime.js";
import { copyText } from "./transfer-client/clipboard.js";
import { setNavigationMode } from "./navigation.js";

function applyTheme(theme) {
  document.body.dataset.theme = theme;
  document.documentElement.style.colorScheme = theme === "system" ? "light dark" : theme;
}

async function bindPreference(id, label, read, write, apply) {
  const group = document.getElementById(id + "-options");
  const options = [...group.querySelectorAll("input")];
  const error = document.getElementById(id + "-error");
  let saved = group.querySelector(":checked").value;

  function select(value) {
    apply(value);
    for (const option of options) option.checked = option.value === value;
  }

  function disableOptions(disabled) {
    for (const option of options) option.disabled = disabled;
  }

  try {
    const value = await read();
    select(value);
    saved = value;
  } catch {
    error.textContent = `无法读取${label}设置，请重新选择。`;
    error.hidden = false;
  }
  disableOptions(false);
  group.addEventListener("change", async event => {
    const value = event.target.value;
    disableOptions(true);
    error.hidden = true;
    select(value);
    try {
      await write(value);
      saved = value;
    } catch {
      select(saved);
      error.textContent = `保存${label}失败，请重试。`;
      error.hidden = false;
    } finally {
      disableOptions(false);
      if (document.activeElement === document.body) group.querySelector(":checked").focus({ preventScroll: true });
    }
  });
}

whenReady(() => {
  const api = toolbox();
  if (!inBrowser) setupBrowser(api.browser);
  bindPreference("theme", "主题", () => api.get_theme(), theme => api.set_theme(theme), applyTheme);
  bindPreference("navigation", "导航位置", () => api.get_navigation_mode(),
    mode => api.set_navigation_mode(mode), setNavigationMode);
});

async function setupBrowser(browser) {
  const el = id => document.getElementById("browser-" + id);
  const addressPicker = DesktopUIKit.createSelect({ id: "browser-address", labelledBy: "browser-address-label" });
  addressPicker.trigger.disabled = true;
  el("address-picker").replaceWith(addressPicker);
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
    addressPicker.trigger.disabled = true;
    addressPicker.close();
    el("error").hidden = true;
    try {
      const state = await action();
      shared = Boolean(state.lan);
      const previous = addressPicker.getValue();
      const descriptions = { "127.0.0.1": "仅本机", "0.0.0.0": "所有网卡" };
      const addresses = state.addresses.map(ip => ({
        value: ip,
        label: descriptions[ip] ? `${ip}（${descriptions[ip]}）` : ip
      }));
      addressPicker.setOptions(addresses, state.addresses.includes(previous) ? previous : undefined);
      el("port").disabled = el("public-url").disabled = shared;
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
      const hasAddress = Boolean(addressPicker.getValue());
      addressPicker.trigger.disabled = shared || !hasAddress;
      el("share").disabled = !shared && !hasAddress;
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
    update(() => browser.share(addressPicker.getValue(), port.value === "" ? 0 : port.valueAsNumber, publicUrl.value));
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
