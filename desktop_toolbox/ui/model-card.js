export const downloadStages = ["connecting", "downloading", "verifying", "checking"];

export function renderModelCard(card, state, size) {
  const { stage, ready, received } = state;
  const active = downloadStages.includes(stage);
  const percent = Math.floor(100 * Math.min(received, size) / size);
  const unit = size >= 1e9 ? 1e9 : 1e6;
  const suffix = unit === 1e9 ? "GB" : "MB";
  const amount = bytes => (bytes / unit).toFixed(unit === 1e9 ? 2 : 0);
  const labels = {
    connecting: "正在连接下载源…",
    downloading: `正在下载 · ${percent}% · ${amount(received)} / ${amount(size)} ${suffix}`,
    verifying: "下载完成，正在校验 SHA-256…",
    checking: "正在校验本地模型…"
  };
  let status = ready ? "已就绪 · CPU 推理" : `首次使用需下载 ${amount(size)} ${suffix}`;
  if (!ready && received > 0) status = `已保留 ${percent}% · 可继续下载`;
  card.querySelector(".model-caption [role=status]").textContent = labels[stage] || status;
  card.querySelector(".model-caption > :first-child").classList.toggle("ready", ready);
  const button = card.querySelector("button");
  button.hidden = ready;
  button.textContent = active ? "暂停下载" : (received ? "继续下载" : "下载模型");
  if (["checking", "verifying"].includes(stage)) button.textContent = "校验中";
  const progress = card.querySelector("progress");
  progress.hidden = !active;
  progress.max = size;
  if (stage === "downloading") progress.value = received;
  else progress.removeAttribute("value");
}
