import os
import platform
import socket
import subprocess
import sys
from collections import Counter
from datetime import datetime
from functools import cache
from pathlib import Path

import psutil

from .transfer import network_addresses


def _read(probe):
    """One unavailable OS counter must not discard the other readings."""
    try:
        return probe()
    except (psutil.Error, OSError, RuntimeError, subprocess.SubprocessError):
        return None


def _processor():
    if sys.platform == "darwin":
        return subprocess.check_output(
            ["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=2,
        ).strip()
    if sys.platform == "win32":
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            return winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    return platform.processor()


@cache
def _identity():
    system = platform.uname()
    bits, linkage = platform.architecture()
    return {
        "os": system.system, "release": system.release, "version": system.version,
        "machine": system.machine, "processor": _read(_processor) or system.processor or None,
        "node": system.node, "bits": bits,
        "linkage": linkage or ("Mach-O" if sys.platform == "darwin" else None),
        "cpu_cores": _read(lambda: psutil.cpu_count(logical=False)),
        "cpu_threads": _read(psutil.cpu_count),
    }


def _tcp_counts():
    if sys.platform == "darwin":
        # psutil's system-wide socket enumeration needs root on macOS. netstat
        # exposes the kernel socket table, including listeners, to normal users.
        output = subprocess.check_output(["/usr/sbin/netstat", "-an", "-p", "tcp"], timeout=2)
        protocols = Counter(line.split(None, 1)[0] for line in output.splitlines() if line.startswith(b"tcp"))
        return protocols[b"tcp4"], protocols[b"tcp6"] + protocols[b"tcp46"]
    families = Counter(connection.family for connection in psutil.net_connections(kind="tcp"))
    return families[socket.AF_INET], families[socket.AF_INET6]


def _counters(probe, *args):
    result = _read(lambda: probe(*args))
    return result._asdict() if result is not None else None


def _system_disk_usage():
    root = Path(os.environ.get("SystemRoot", "C:\\")).anchor if sys.platform == "win32" else "/"
    disk = _counters(psutil.disk_usage, root)
    if sys.platform == "darwin" and disk is not None:
        # APFS shares total and free space across volumes, but psutil's used counts only the root volume.
        disk["used"] = disk["total"] - disk["free"]
        disk["percent"] = round(100 * disk["used"] / disk["total"], 1) if disk["total"] else 0.0
    return disk


def _protected_process(pid):
    if pid == os.getpid():
        return "工具箱主进程"
    if pid <= 1 or (sys.platform == "win32" and pid == 4):
        return "系统保留进程"
    return None


def _start_process_sample():
    # Each request owns its baselines, even when several clients sample at once.
    processes = []
    for pid in psutil.pids():
        try:
            proc = psutil.Process(pid)
            _read(proc.cpu_percent)
            processes.append(proc)
        except psutil.NoSuchProcess:
            continue
    return processes


def _process_rows(processes, threads):
    rows = []
    for proc in processes:
        try:
            info = proc.as_dict(["name", "create_time", "cpu_percent", "memory_info"])
        except psutil.NoSuchProcess:
            continue
        memory = info["memory_info"]
        cpu = info["cpu_percent"]
        if sys.platform == "win32" and proc.pid == 0:  # System Idle Process
            cpu = None
        reason = _protected_process(proc.pid)
        if not info["create_time"] and not reason:
            reason = "无法核对进程启动时间"
        rows.append({
            "pid": proc.pid, "name": info["name"], "created": info["create_time"],
            "cpu": round(cpu / threads, 2) if cpu is not None and threads else None,
            "memory": memory.rss if memory is not None else None, "protected": reason,
        })
    return rows


def terminate_process(pid, created):
    if type(pid) is not int or type(created) not in (int, float) or created <= 0:
        raise ValueError("进程标识无效，请刷新列表。")
    reason = _protected_process(pid)
    if reason:
        raise ValueError(f"无法结束{reason}。")
    try:
        proc = psutil.Process(pid)
        if proc.create_time() != created:
            raise ValueError("原进程已退出，PID 已被其他进程使用。")
        proc.terminate()
    except psutil.NoSuchProcess as exc:
        raise ValueError("该进程已退出。") from exc
    except psutil.AccessDenied as exc:
        raise ValueError("当前用户没有结束该进程的权限。") from exc


def snapshot(include_processes=False):
    identity = _identity()
    # Webview dispatches calls on different threads. Measure a real interval
    # instead of relying on cpu_percent's per-thread previous sample.
    processes = _read(_start_process_sample) if include_processes else None
    cpu = _read(lambda: psutil.cpu_percent(interval=0.12))
    rows = _read(lambda: _process_rows(processes, identity["cpu_threads"])) if processes is not None else None
    frequency = _read(getattr(psutil, "cpu_freq", lambda: None))
    tcp4, tcp6 = _read(_tcp_counts) or (None, None)
    addresses = _read(network_addresses)
    boot = _read(psutil.boot_time)
    now = datetime.now().astimezone()
    return {
        **identity,
        **({"processes": rows} if include_processes else {}),
        "cpu_usage": cpu, "cpu_freq": frequency.current if frequency else None,
        "memory": _counters(psutil.virtual_memory), "swap": _counters(psutil.swap_memory),
        "disk": _system_disk_usage(), "disk_io": _counters(psutil.disk_io_counters),
        "network": _counters(psutil.net_io_counters), "load_avg": _read(psutil.getloadavg),
        "process_count": _read(lambda: len(psutil.pids())), "boot_time": int(boot) if boot else None,
        "ip_address": addresses[0] if addresses else None,
        "tcp4_connection_count": tcp4, "tcp6_connection_count": tcp6,
        "timestamp": int(now.timestamp()), "current_time": now.strftime("%Y-%m-%d %H:%M:%S"),
        "time_zone": now.tzname(),
    }
