export const downloadingFFmpeg = stage => ["connecting", "downloading"].includes(stage);

export function renderFFmpegCard(card, engine, pending) {
  card.hidden = engine.ready;
  const button = card.querySelector("button");
  const progress = card.querySelector("progress");
  const size = ((engine.size - engine.received) / 1e6).toFixed(1);
  const percent = engine.size ? Math.floor(100 * engine.received / engine.size) : 0;
  const component = engine.missing.length === 1 && engine.missing[0] === "ffprobe" ? "ffprobe" : "FFmpeg";
  const labels = {
    connecting: "正在连接下载源…", downloading: "正在下载 · " + percent + "%",
    verifying: "正在校验并安装…", checking: "正在校验本地程序…", paused: "已暂停 · 还需下载 " + size + " MB"
  };
  card.querySelector("[role=status]").textContent = engine.error || labels[engine.stage] || ("需下载 " + size + " MB");
  button.textContent = downloadingFFmpeg(engine.stage) ? "暂停下载" : "下载 " + component;
  if (engine.stage === "paused") button.textContent = "继续下载";
  button.disabled = Boolean(pending || !engine.size || ["verifying", "checking"].includes(engine.stage));
  progress.hidden = !downloadingFFmpeg(engine.stage) && !["verifying", "checking"].includes(engine.stage);
  progress.max = engine.size || 1;
  if (engine.stage === "downloading") progress.value = engine.received;
  else progress.removeAttribute("value");
}
