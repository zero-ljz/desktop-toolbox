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


def snapshot():
    identity = _identity()
    # Webview dispatches calls on different threads. Measure a real interval
    # instead of relying on cpu_percent's per-thread previous sample.
    cpu = _read(lambda: psutil.cpu_percent(interval=0.12))
    frequency = _read(getattr(psutil, "cpu_freq", lambda: None))
    tcp4, tcp6 = _read(_tcp_counts) or (None, None)
    root = Path(os.environ.get("SystemRoot", "C:\\")).anchor if sys.platform == "win32" else "/"
    addresses = _read(network_addresses)
    boot = _read(psutil.boot_time)
    now = datetime.now().astimezone()
    return {
        **identity,
        "cpu_usage": cpu, "cpu_freq": frequency.current if frequency else None,
        "memory": _counters(psutil.virtual_memory), "swap": _counters(psutil.swap_memory),
        "disk": _counters(psutil.disk_usage, root), "disk_io": _counters(psutil.disk_io_counters),
        "network": _counters(psutil.net_io_counters), "load_avg": _read(psutil.getloadavg),
        "process_count": _read(lambda: len(psutil.pids())), "boot_time": int(boot) if boot else None,
        "ip_address": addresses[0] if addresses else None,
        "tcp4_connection_count": tcp4, "tcp6_connection_count": tcp6,
        "timestamp": int(now.timestamp()), "current_time": now.strftime("%Y-%m-%d %H:%M:%S"),
        "time_zone": now.tzname(),
    }
