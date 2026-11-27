const unavailable = "不可用";
const numbers = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });

export function bytes(value) {
  if (!Number.isFinite(value)) return unavailable;
  const units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"];
  const index = Math.min(units.length - 1, Math.floor(Math.log2(Math.max(1, value)) / 10));
  return numbers.format(value / 1024 ** index) + "\u00a0" + units[index];
}

export function loadAverage(load) {
  return load?.map(value => value.toFixed(2)).join(" / ") ?? unavailable;
}

const labels = {
  os: "操作系统", release: "系统发行版本", version: "系统版本", machine: "机器架构",
  processor: "处理器型号", node: "主机名", bits: "程序位数", linkage: "可执行文件格式",
  cpu_usage: "CPU 使用率", cpu_freq: "CPU 报告频率", cpu_cores: "物理核心", cpu_threads: "逻辑线程",
  process_count: "进程数", load_avg: "平均负载（1 / 5 / 15 分钟）",
  boot_time: "启动时间", timestamp: "Unix 时间戳", current_time: "本地采样时间", time_zone: "时区",
  ip_address: "本机 IPv4", tcp4_connection_count: "TCP / IPv4 连接", tcp6_connection_count: "TCP / IPv6 连接",
  total: "总容量", available: "可用", percent: "使用率", used: "已用", free: "空闲",
  active: "活跃", inactive: "非活跃", wired: "锁定", cached: "缓存", buffers: "缓冲区",
  shared: "共享", slab: "内核缓存", sin: "累计换入", sout: "累计换出",
  read_count: "读取次数", write_count: "写入次数", read_bytes: "读取字节", write_bytes: "写入字节",
  read_time: "读取耗时", write_time: "写入耗时", busy_time: "忙碌时间",
  read_merged_count: "合并读取次数", write_merged_count: "合并写入次数",
  bytes_sent: "发送字节", bytes_recv: "接收字节", packets_sent: "发送包数", packets_recv: "接收包数",
  errin: "接收错误", errout: "发送错误", dropin: "接收丢包", dropout: "发送丢包"
};

function fields(snapshot, keys) {
  return Object.fromEntries(keys.split(" ").map(key => [key, snapshot[key]]));
}

function groups(view, data) {
  switch (view) {
    case "system": return [
      ["主机", fields(data, "node os machine release bits linkage version")],
      ["处理器", fields(data, "processor cpu_freq cpu_cores cpu_threads cpu_usage load_avg")],
      ["运行时间", fields(data, "boot_time process_count current_time time_zone timestamp")]
    ];
    case "memory": return [["物理内存", data.memory], ["交换空间", data.swap]];
    case "disk": return [["系统卷", data.disk], ["磁盘 I/O · 全部设备累计", data.disk_io]];
    case "network": return [
      ["地址与连接", fields(data, "ip_address tcp4_connection_count tcp6_connection_count")],
      ["网络 I/O · 全部接口累计", data.network]
    ];
  }
}

function format(key, value, snapshot) {
  if (value == null || value === "") return unavailable;
  if (key === "load_avg") return loadAverage(value);
  if (key === "boot_time") return new Date(value * 1000).toLocaleString("sv-SE", { hour12: false });
  if (key === "timestamp") return String(value);
  if (key === "cpu_freq") {
    // psutil 7.2 can misinterpret the frequency table units on M-series CPUs.
    const suspect = snapshot.os === "Darwin" && snapshot.machine === "arm64" && value < 100;
    return numbers.format(value) + (suspect ? " MHz（异常读数）" : " MHz");
  }
  if (key === "cpu_usage" || key === "percent") return numbers.format(value) + "%";
  if (key.endsWith("_time") && typeof value === "number") return numbers.format(value) + " ms";
  if (/bytes|^(total|available|used|free|active|inactive|wired|cached|buffers|shared|slab|sin|sout)$/.test(key)) return bytes(value);
  return typeof value === "number" ? numbers.format(value) : String(value);
}

const container = document.getElementById("monitor-fields");
let layout = "";
let cells = [];

export function renderDetails(view, snapshot) {
  if (view === "raw") {
    if (layout !== view) container.replaceChildren(document.createElement("pre"));
    layout = view;
    container.firstChild.textContent = JSON.stringify(snapshot, null, 2);
    return;
  }
  const sections = groups(view, snapshot);
  const signature = JSON.stringify([view, ...sections.map(([, data]) => Object.keys(data ?? {}))]);
  if (layout !== signature) {
    layout = signature;
    cells = [];
    container.replaceChildren();
    for (const [title, data] of sections) {
      const heading = document.createElement("h3");
      heading.textContent = title;
      container.append(heading);
      if (!data) {
        const message = document.createElement("p");
        message.textContent = "当前系统未提供此项数据";
        container.append(message);
        continue;
      }
      const list = document.createElement("dl");
      for (const key of Object.keys(data)) {
        const row = document.createElement("div");
        const name = document.createElement("dt");
        const value = document.createElement("dd");
        if (key === "version") row.className = "monitor-wide-field";
        name.textContent = labels[key] ?? key;
        name.title = key;
        row.append(name, value);
        list.append(row);
        cells.push(value);
      }
      container.append(list);
    }
  }
  let index = 0;
  for (const [, data] of sections) {
    for (const [key, value] of Object.entries(data ?? {})) {
      const cell = cells[index++];
      const display = format(key, value, snapshot);
      if (cell.textContent !== display) cell.textContent = display;
    }
  }
}
