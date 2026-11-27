import { copyText } from "./clipboard.js";

const encoder = new TextEncoder();
const time = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" });

export function bindTextPanel(root, send) {
  const input = root.querySelector("textarea");
  const submit = root.querySelector("button[type=submit]");
  const status = root.querySelector("[role=status]");
  const list = root.querySelector("ul");
  let unavailable = "连接后即可发送。", feedback = "", sending = false, bytes = 0;

  function controls() {
    const tooLong = bytes > 64 * 1024;
    submit.disabled = Boolean(unavailable || sending || tooLong || !input.value.trim());
    status.textContent = tooLong ? "每条文本最多 64 KiB，请分段发送。" : sending ? "正在发送…" : feedback || unavailable;
  }

  input.oninput = () => {
    bytes = encoder.encode(input.value).length;
    feedback = "";
    controls();
  };
  input.onkeydown = event => {
    if (event.key === "Enter" && !event.isComposing && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      if (!submit.disabled) submit.click();
    }
  };
  root.querySelector("form").onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled) return;
    const text = input.value;
    sending = true;
    controls();
    try {
      await send(text);
      if (input.value === text) {
        input.value = "";
        bytes = 0;
      }
      feedback = "已发送";
    } catch (error) {
      feedback = error.message || "发送失败，请重试。";
    } finally {
      sending = false;
      controls();
    }
  };

  function row(item) {
    const li = document.createElement("li");
    li.dataset.id = String(item.id);
    const info = document.createElement("div");
    const from = document.createElement("small");
    const source = item.direction === "send" ? "电脑发出" : "来自 " + item.peer;
    from.textContent = source + " · " + time.format(new Date(item.time * 1000));
    const body = document.createElement("p");
    body.dir = "auto";
    body.textContent = item.text;
    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "quiet text";
    copy.textContent = "复制";
    copy.onclick = async () => {
      try {
        await copyText(item.text);
        feedback = "已复制";
      } catch {
        const range = document.createRange();
        range.selectNodeContents(body);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        feedback = "已选中文本，请使用系统复制。";
      }
      controls();
    };
    info.append(from, body);
    li.append(info, copy);
    return li;
  }

  return {
    setAvailability(reason) {
      if (reason !== unavailable) feedback = "";
      unavailable = reason;
      controls();
    },
    show(items) {
      const existing = new Map([...list.children].map(li => [li.dataset.id, li]));
      for (const [index, item] of items.entries()) {
        const id = String(item.id);
        const li = existing.get(id) || row(item);
        if (list.children[index] !== li) list.insertBefore(li, list.children[index] || null);
        existing.delete(id);
      }
      for (const li of existing.values()) li.remove();
    }
  };
}
