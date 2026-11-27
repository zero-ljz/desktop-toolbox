const numbers = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });

export function bytes(value) {
  if (!Number.isFinite(value)) return "不可用";
  const units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"];
  const index = Math.min(units.length - 1, Math.floor(Math.log2(Math.max(1, value)) / 10));
  return numbers.format(value / 1024 ** index) + "\u00a0" + units[index];
}
