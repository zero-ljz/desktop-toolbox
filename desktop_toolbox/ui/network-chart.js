export function drawLatency(canvas, samples, hasGateway) {
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (!width || !height) return;
  const scale = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(scale, 0, 0, scale, 0, 0);
  const style = getComputedStyle(canvas);
  const left = 54, right = width - 8, top = 12, bottom = height - 27;
  const end = Math.max(60, samples.at(-1)?.t || 0);
  const points = samples.filter(sample => sample.t >= end - 60);
  const maximum = Math.max(1, ...points.flatMap(p => [p.target || 0, p.gateway || 0]));
  const step = 10 ** Math.floor(Math.log10(maximum));
  const limit = Math.ceil(maximum / step) * step;
  ctx.font = "11px sans-serif";
  ctx.lineWidth = 1;
  for (const fraction of [0, .5, 1]) {
    const y = bottom - fraction * (bottom - top);
    ctx.strokeStyle = style.getPropertyValue("--ds-border-hover");
    ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(right, y); ctx.stroke();
    ctx.fillStyle = style.color;
    ctx.fillText(Number((limit * fraction).toFixed(1)) + " ms", 1, y + 4);
  }
  for (const [i, align] of [[0, "left"], [.5, "center"], [1, "right"]]) {
    ctx.textAlign = align;
    ctx.fillText(Math.round(end - 60 + 60 * i) + " 秒", left + i * (right - left), height - 3);
  }
  const keys = hasGateway ? ["gateway", "target"] : ["target"];
  for (const key of keys) {
    let last = null;
    ctx.lineWidth = 2;
    ctx.strokeStyle = ctx.fillStyle = style.getPropertyValue("--net-" + key).trim();
    for (const point of points) {
      const x = left + (point.t - end + 60) / 60 * (right - left);
      if (point[key] == null) {
        const y = bottom - (key === "target" ? 3 : 11);
        ctx.beginPath(); ctx.moveTo(x - 3, y - 3); ctx.lineTo(x + 3, y + 3);
        ctx.moveTo(x + 3, y - 3); ctx.lineTo(x - 3, y + 3); ctx.stroke();
        last = null;
      } else {
        const y = bottom - point[key] / limit * (bottom - top);
        if (last) {
          ctx.beginPath(); ctx.moveTo(last.x, last.y); ctx.lineTo(x, y); ctx.stroke();
        }
        ctx.beginPath(); ctx.arc(x, y, 2, 0, 2 * Math.PI); ctx.fill();
        last = { x, y };
      }
    }
  }
}
