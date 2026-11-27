import { toolbox } from "./runtime.js";

export function bindDnsEditor(refresh, tryServer) {
  const field = name => document.getElementById("net-editor-" + name);
  const form = document.getElementById("net-dns-editor");
  let adapter, profile, request = 0, writing = false;

  function status(text = "") {
    field("status").textContent = text;
    field("status").hidden = !text;
  }
  const servers = () => field("servers").value.trim().split(/[\s,，]+/).filter(Boolean);
  function controls() {
    const disabled = !profile || writing;
    field("servers").disabled = disabled;
    field("apply").disabled = disabled || !servers().length;
    field("test").disabled = disabled || !servers().length;
    field("auto").disabled = disabled || (!profile.servers.length && profile.auto4 && profile.auto6);
    field("undo").hidden = !profile?.canUndo;
    field("undo").disabled = disabled;
    field("close").disabled = writing;
  }
  function display(next) {
    profile = next;
    const mode = auto => auto ? "自动获取" : "手动";
    let description = "IPv4 " + mode(next.auto4) + " · IPv6 " + mode(next.auto6);
    if (next.auto4 === next.auto6) description = mode(next.auto4);
    if (next.servers.length && next.auto4 && next.auto6) description += "，另有手动服务器";
    field("title").textContent = "编辑 DNS · " + [adapter, next.label].filter((s, i, a) => a.indexOf(s) === i).join(" / ");
    field("mode").textContent = "当前配置 · " + description;
    field("servers").value = next.servers.join("\n");
    controls();
  }
  async function open(name) {
    if (writing) { field("title").focus(); return; }
    const version = ++request;
    profile = null;
    adapter = name;
    form.hidden = false;
    field("title").textContent = "编辑 DNS · " + name;
    field("mode").textContent = "";
    field("servers").value = "";
    field("title").focus();
    status("正在读取主机配置…");
    controls();
    try {
      const next = await toolbox().network.dns_profile(name);
      if (version !== request) return;
      display(next);
      status();
    } catch (error) { if (version === request) status(error.message); }
  }
  async function change(action) {
    if (writing || !profile) return;
    writing = true;
    controls();
    status("正在更新主机的 DNS 配置…");
    try {
      const next = await toolbox().network.change_dns(adapter, profile.version, action, servers());
      display(next);
      status({ manual: "已应用 DNS。", auto: "已恢复自动获取。", undo: "已撤销本次修改。" }[action]);
      await refresh();
    } catch (error) {
      status(error.message);
    } finally { writing = false; controls(); }
  }
  form.onsubmit = event => { event.preventDefault(); void change("manual"); };
  field("auto").onclick = () => change("auto");
  field("undo").onclick = () => change("undo");
  field("servers").oninput = controls;
  field("test").onclick = () => tryServer(servers()[0]);
  field("close").onclick = () => {
    request++;
    form.hidden = true;
    const trigger = Array.from(document.querySelectorAll(".net-edit")).find(b => b.dataset.interface === adapter);
    (trigger || document.getElementById("net-refresh")).focus();
  };
  return open;
}
