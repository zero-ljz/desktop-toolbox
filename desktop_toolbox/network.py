"""Host-side network tools and cancellable diagnostics."""

import asyncio
import copy
import ipaddress
import queue
import re
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from . import dns_settings, network_discovery, network_dns, network_interfaces
from .network_interfaces import command_args, domain_input, gateways, ip_input, process_options, route_for
from .network_tcp import TcpPortCheck, port_range


def _resolve(target):
    try:
        return ip_input(target)
    except ValueError:
        name = domain_input(target)
    try:
        family, _, _, _, addr = socket.getaddrinfo(name, None, type=socket.SOCK_STREAM)[0]
    except socket.gaierror as exc:
        raise ValueError(f"系统无法解析 {name}。") from exc
    if family == socket.AF_INET6 and addr[3]:
        return f"{addr[0]}%{addr[3]}"
    return addr[0]


def _decode(data):
    return data.decode("oem" if sys.platform == "win32" else "utf-8", "replace")


def _ping_args(ip):
    v6 = ":" in ip
    if sys.platform == "win32":
        return command_args("ping", "-6" if v6 else "-4", "-n", "1", "-w", "1000", ip)
    if sys.platform == "darwin":
        return command_args("ping6" if v6 else "ping", "-n", "-c", "1", ip)
    return command_args("ping", "-6" if v6 else "-4", "-n", "-c", "1", "-W", "1", ip)


def _ping(ip):
    try:
        result = subprocess.run(_ping_args(ip), capture_output=True, timeout=1.6, **process_options())
    except subprocess.TimeoutExpired:
        return None
    text = _decode(result.stdout)
    if sys.platform == "win32":
        match = re.search(r"([=<])\s*(\d+(?:[.,]\d+)?)\s*ms\b", text, re.I)
    else:
        match = re.search(r"\btime([=<])\s*(\d+(?:[.,]\d+)?)\s*ms\b", text)
    if match:
        # A value below the clock resolution is plotted at half the upper bound.
        return float(match[2].replace(",", ".")) / (2 if match[1] == "<" else 1)
    if result.stderr.strip() and result.returncode:
        raise ValueError("Ping 探测失败：" + _decode(result.stderr).strip()[:220])
    return None


class _QualitySeries:
    def __init__(self):
        self.count = self.received = self.differences = 0
        self.total = self.variation = 0.0
        self.previous = None

    def record(self, ms):
        self.count += 1
        if ms is not None:
            self.received += 1
            self.total += ms
            if self.previous is not None:
                self.variation += abs(ms - self.previous)
                self.differences += 1
        self.previous = ms
        return {"count": self.count, "loss": round(100 * (self.count - self.received) / self.count, 1),
                "mean": round(self.total / self.received, 2) if self.received else None,
                "jitter": round(self.variation / self.differences, 2) if self.differences else None}


def _trace_args(ip):
    if sys.platform == "win32":
        return command_args("tracert", "-6" if ":" in ip else "-4", "-h", "30", "-w", "1000", ip)
    if sys.platform == "darwin":
        name = "traceroute6" if ":" in ip else "traceroute"
        flags = ["-l"] if name == "traceroute6" else []
        return command_args(name, *flags, "-m", "30", "-q", "2", "-w", "1", ip)
    return command_args("traceroute", "-6" if ":" in ip else "-4", "-m", "30", "-q", "2", "-w", "1", ip)


def _trace_hop(line):
    match = re.match(r"^\s*(\d+)\s+(.+)", line)
    if not match:
        return None
    body = match[2]
    addresses, hosts = [], []
    for token in body.split():
        token = token.strip("()[]")
        try:
            address = str(ipaddress.ip_address(token))
        except ValueError:
            continue
        if address not in addresses:
            addresses.append(address)
    for hostname in re.findall(r"(\S+)\s+[\[(][^\s]+[\])]", body):
        if hostname not in addresses:
            hosts.append(hostname)
    timings = re.findall(r"(<\s*\d+|\d+(?:[.,]\d+)?)\s*ms\b|(?P<timeout>\*)", body, re.I)
    probes = ["*" if star else ms.replace(" ", "") + " ms" for ms, star in timings]
    flags = re.findall(r"![\w<>-]+", body)
    return {"hop": int(match[1]), "ips": addresses, "names": list(dict.fromkeys(hosts)),
            "probes": probes, "flags": flags}


class NetworkTool:
    def __init__(self):
        self._dns_settings = dns_settings.DnsSettings()
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._worker = None
        self._tcp = None
        self._closed = False
        self._state = {"id": 0, "stage": "idle"}

    def configuration(self):
        return network_interfaces.snapshot()

    def discover(self, interface):
        return network_discovery.discover(interface)

    def route(self, target):
        return route_for(target)

    def dns(self, domain, kind="A", server=""):
        return network_dns.lookup(domain, kind, server)

    def dns_profile(self, interface):
        return self._dns_settings.get(interface)

    def change_dns(self, interface, version, action, servers=None):
        return self._dns_settings.change(interface, version, action, servers)

    def flush_dns(self):
        dns_settings.flush_cache()

    def status(self, page=1, connected_only=False):
        with self._lock:
            state = copy.deepcopy(self._state)
            if self._tcp is not None:
                state["tcp"] = self._tcp.snapshot(page, connected_only)
            return state

    def _update(self, **changes):
        with self._lock:
            self._state.update(changes)

    def start(self, mode, target, duration=60, ports=""):
        if mode not in ("trace", "quality", "tcp") or type(duration) != int or duration not in (0, 60):
            raise ValueError("请选择有效的诊断方式和时长。")
        try:
            target = ip_input(target)
        except ValueError:
            target = domain_input(target)
        with self._lock:
            if self._closed or self._worker:
                raise ValueError("已有诊断正在进行，请先停止。")
            self._tcp = TcpPortCheck(*port_range(ports)) if mode == "tcp" else None
            self._cancel.clear()
            self._state = {"id": self._state["id"] + 1, "stage": "running", "mode": mode, "target": target,
                           "duration": duration, "ip": "", "gateway": "", "hops": [], "reached": False,
                           "samples": [], "stats": {}, "elapsed": 0, "error": ""}
            self._worker = threading.Thread(target=self._run, args=(mode, target, duration), daemon=True)
            self._worker.start()
            return self.status()

    def stop(self, task_id):
        with self._lock:
            if task_id != self._state["id"]:
                raise ValueError("诊断任务已更换，请刷新。")
            if self._worker:
                self._state["stage"] = "stopping"
                self._cancel.set()
            return self.status()

    def _run(self, mode, target, duration):
        # OS name resolution and routing calls may block even after the user stops.
        # Only this worker publishes state, so an old lookup cannot update a new job.
        ready = queue.Queue(maxsize=1)

        def prepare():
            try:
                ip = _resolve(target)
                interface, gateway = "", ""
                if mode == "quality":
                    interface = route_for(ip)["interface"]
                    choices = gateways().get(interface, [])
                    gateway = next((g for g in choices if (":" in g) == (":" in ip)), "")
                ready.put((ip, interface, gateway))
            except Exception as exc:
                ready.put(exc)

        error = ""
        try:
            threading.Thread(target=prepare, daemon=True).start()
            deadline = time.monotonic() + 30
            while not self._cancel.is_set():
                try:
                    result = ready.get(timeout=0.2)
                except queue.Empty:
                    if time.monotonic() >= deadline:
                        raise ValueError("解析目标或读取路由超时。")
                    continue
                if isinstance(result, Exception):
                    raise result
                ip, interface, gateway = result
                self._update(ip=ip, interface=interface, gateway=gateway)
                if mode == "trace":
                    self._trace(ip)
                elif mode == "tcp":
                    asyncio.run(self._tcp.run(ip, self._cancel))
                else:
                    self._quality(ip, gateway, duration)
                break
        except Exception as exc:
            error = str(exc)
        finally:
            with self._lock:
                if self._cancel.is_set():
                    self._state.update(stage="stopped", error="")
                else:
                    self._state.update(stage="error" if error else "done", error=error)
                self._worker = None

    def _quality(self, ip, gateway, duration):
        series = {"target": _QualitySeries()}
        if gateway:
            series["gateway"] = _QualitySeries()
        history = deque(maxlen=120)
        start = time.monotonic()
        with ThreadPoolExecutor(max_workers=2) as pool:
            while not self._cancel.is_set() and (not duration or time.monotonic() - start < duration):
                tick = time.monotonic()
                targets = {"target": ip, "gateway": gateway}
                futures = {addr: pool.submit(_ping, addr) for addr in dict.fromkeys(targets[k] for k in series)}
                values = {key: futures[targets[key]].result() for key in series}
                if self._cancel.is_set():
                    break
                history.append({"t": round(tick - start, 2), **values})
                self._update(samples=list(history), stats={k: series[k].record(ms) for k, ms in values.items()},
                             elapsed=round(time.monotonic() - start))
                self._cancel.wait(max(0, tick + 1 - time.monotonic()))
        self._update(elapsed=round(time.monotonic() - start))

    def _trace(self, ip):
        lines = queue.Queue()
        with subprocess.Popen(_trace_args(ip), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              **process_options()) as process:
            def read():
                for line in process.stdout:
                    lines.put(_decode(line).strip())
                lines.put(None)
            reader = threading.Thread(target=read, daemon=True)
            reader.start()
            start = time.monotonic()
            hops, last = [], ""
            try:
                while not self._cancel.is_set():
                    if time.monotonic() - start > 120:
                        raise ValueError("路径查询已超时，已保留收到的节点。")
                    try:
                        line = lines.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    if line is None:
                        if process.wait() or not hops:
                            raise ValueError(last or "系统路径查询未返回完整结果。")
                        break
                    hop = _trace_hop(line)
                    if not hop:
                        last = line or last
                        continue
                    hops.append(hop)
                    reached = not hop["flags"] and any(i.split("%")[0] == ip.split("%")[0] for i in hop["ips"])
                    self._update(hops=list(hops), reached=reached, elapsed=round(time.monotonic() - start))
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
                reader.join()

    def _close(self):
        with self._lock:
            self._closed = True
            self._cancel.set()
            worker = self._worker
        if worker:
            worker.join(timeout=2)
