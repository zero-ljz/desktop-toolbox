import { inBrowser, toolbox, whenReady } from "./runtime.js";

const el = id => document.getElementById("hosts-" + id);
const panel = document.getElementById("net-hosts");
let api, saved, draft = [], editing = null, review = null, busy = false;
let offset = 0, searchId = 0, searchTimer, verifyId = 0;
const status = message => { el("status").textContent = message; };
const same = (left, right) => JSON.stringify(left) === JSON.stringify(right);
const dirty = () => saved && !same(saved.rules, draft);
const formPending = () => editing !== null || ["domain", "ip", "note"].some(id => el(id).value);

function node(tag, text, cls) {
  const item = document.createElement(tag);
  if (text != null) item.textContent = text;
  if (cls) item.className = cls;
  return item;
}
function action(label, handler) {
  const button = node("button", label, "quiet");
  button.type = "button";
  button.onclick = handler;
  return button;
}
function controls() {
  el("fields").disabled = busy || !saved || Boolean(review);
  el("refresh").disabled = busy;
  el("preview").disabled = busy || !dirty() || formPending() || Boolean(review);
  el("undo").disabled = busy || !saved?.canUndo || dirty() || formPending() || Boolean(review);
  el("discard").hidden = !dirty() || Boolean(review);
  el("discard").disabled = busy;
  el("draft").textContent = dirty() ? "有未应用的草稿" : "";
  el("review").hidden = !review;
  el("apply").disabled = busy;
  el("cancel-review").disabled = busy;
}
function resetForm() {
  editing = null;
  el("form").reset();
  el("add").textContent = "加入草稿";
  el("cancel-edit").hidden = true;
}
function edit(row) {
  editing = row;
  for (const key of ["domain", "ip", "note"]) el(key).value = row[key];
  el("add").textContent = "更新草稿";
  el("cancel-edit").hidden = false;
  el("domain").focus();
  controls();
}
function changed() {
  review = null;
  ++verifyId;
  status("");
  renderManaged();
  controls();
}
async function verify(row) {
  const id = ++verifyId;
  status("正在验证 " + row.domain + "…");
  try {
    const result = await api.verify(row.ip, row.domain);
    if (id !== verifyId) return;
    status([row.domain, "期望 " + result.expected, "系统解析 " + (result.actual.join("、") || "无地址"),
      result.error || (result.matches ? "匹配" : "未匹配")].join(" · "));
  } catch (error) { if (id === verifyId) status(error.message); }
}
function renderManaged() {
  const query = el("search").value.trim().toLowerCase();
  const shown = draft.filter(r => [r.ip, r.domain, r.note].some(v => v.toLowerCase().includes(query)));
  const list = el("managed");
  list.replaceChildren();
  if (!shown.length) {
    list.append(node("p", query ? "没有匹配的工具箱规则。" : "暂无工具箱规则。", "net-caption"));
  }
  for (const row of shown) {
    const line = node("div", null, "hosts-rule");
    const info = node("div");
    info.append(node("strong", row.domain), node("small", [row.ip, row.note].filter(Boolean).join(" · ")));
    line.append(info);
    if (inBrowser) {
      line.append(node("span", row.enabled ? "已启用" : "已停用"));
    } else {
      const label = node("label", null, "winui-checkbox-option");
      const toggle = node("input", null, "winui-checkbox");
      toggle.type = "checkbox";
      toggle.checked = row.enabled;
      toggle.disabled = busy || Boolean(review);
      toggle.setAttribute("aria-label", "启用 " + row.domain);
      toggle.onchange = () => { row.enabled = toggle.checked; changed(); };
      label.append(toggle, "启用");
      const modify = action("编辑", () => edit(row));
      const remove = action("移除", () => {
        if (editing === row) resetForm();
        draft.splice(draft.indexOf(row), 1);
        changed();
      });
      modify.disabled = remove.disabled = busy || formPending() || Boolean(review);
      line.append(label, modify, remove);
    }
    line.append(action("验证解析", () => void verify(row)));
    list.append(line);
  }
}
async function search() {
  if (!api) return;
  const id = ++searchId;
  const query = el("search").value;
  try {
    const result = await api.search(query, offset);
    if (id !== searchId) return;
    const list = el("external");
    list.replaceChildren();
    for (const row of result.rows) {
      const line = node("div", null, "hosts-rule");
      const info = node("div");
      info.append(node("span", row.raw), node("small", "第 " + row.line + " 行"));
      line.append(info);
      for (const domain of row.domains) {
        const label = row.domains.length === 1 ? "验证解析" : "验证 " + domain;
        line.append(action(label, () => void verify({ ip: row.ip, domain })));
      }
      list.append(line);
    }
    if (!result.rows.length) list.append(node("p", "没有匹配的原文件映射。", "net-caption"));
    el("count").textContent = result.rows.length
      ? (offset + 1) + "–" + (offset + result.rows.length) + " / " + result.total : "0 条";
    el("prev").hidden = offset === 0;
    el("next").hidden = offset + result.rows.length >= result.total;
  } catch (error) { if (id === searchId) status(error.message); }
}
function accept(snapshot) {
  saved = snapshot;
  draft = snapshot.rules.map(row => ({ ...row }));
  review = null;
  resetForm();
  el("path").textContent = snapshot.path;
  offset = 0;
  void search();
}
async function run(operation) {
  if (busy || !api) return;
  busy = true;
  ++verifyId;
  status("");
  controls();
  renderManaged();
  try { await operation(); }
  catch (error) { status(error.message); }
  finally { busy = false; renderManaged(); controls(); }
}
function refresh() {
  return run(async () => {
    const next = await api.snapshot();
    if (dirty() || formPending()) {
      if (!same(saved.rules, next.rules)) {
        status("工具箱规则已在外部更改。请先放弃草稿或取消输入，再重新读取。");
        return;
      }
      saved = next;
      review = null;
      void search();
      status("已重新读取原文件，草稿已保留。");
    } else {
      accept(next);
    }
  });
}
el("form").onsubmit = event => {
  event.preventDefault();
  void run(async () => {
    const row = await api.validate({ ip: el("ip").value, domain: el("domain").value,
      note: el("note").value, enabled: editing?.enabled ?? true });
    if (editing) draft[draft.indexOf(editing)] = row;
    else draft.push(row);
    resetForm();
  });
};
el("form").oninput = () => {
  el("cancel-edit").hidden = !formPending();
  renderManaged();
  controls();
};
for (const key of ["ip", "domain"]) {
  el(key).addEventListener("paste", event => {
    const text = event.clipboardData?.getData("text/plain").trim();
    const match = text?.match(/^([a-f0-9:.]+)[ \t]+([^\s#]+)(?:[ \t]*#[ \t]*(.*))?$/i);
    if (!match) return;
    event.preventDefault();
    el("ip").value = match[1];
    el("domain").value = match[2];
    if (match[3] !== undefined) el("note").value = match[3];
    el("form").dispatchEvent(new Event("input"));
  });
}
el("cancel-edit").onclick = () => { resetForm(); changed(); };
el("discard").onclick = () => { draft = saved.rules.map(row => ({ ...row })); resetForm(); changed(); };
el("refresh").onclick = refresh;
el("search").oninput = () => {
  offset = 0;
  ++searchId;
  renderManaged();
  clearTimeout(searchTimer);
  searchTimer = setTimeout(search, 180);
};
el("prev").onclick = () => { offset = Math.max(0, offset - 50); void search(); };
el("next").onclick = () => { offset += 50; void search(); };
function preview(undo) {
  return run(async () => {
    const rules = undo ? null : draft;
    const plan = await api.preview(saved.version, rules);
    if (!plan.lines.length) { status("没有需要写入的更改。"); return; }
    review = { version: plan.version, rules };
    el("review-title").textContent = undo ? "撤销预览" : "变更预览";
    el("diff").textContent = plan.lines.join("\n");
    el("apply").textContent = undo ? "确认撤销" : "应用更改";
  });
}
el("preview").onclick = () => preview(false);
el("undo").onclick = () => preview(true);
el("cancel-review").onclick = () => { review = null; renderManaged(); controls(); };
el("apply").onclick = () => run(async () => {
  const { version, rules } = review;
  review = null;
  accept(await api.apply(version, rules));
  status(rules === null ? "已撤销上次应用。" : "已应用，可验证系统解析结果。");
});
whenReady(() => {
  api = toolbox().hosts;
  const opened = () => { if (!panel.hidden && !saved) void refresh(); };
  new MutationObserver(opened).observe(panel, { attributes: true, attributeFilter: ["hidden"] });
  opened();
});
