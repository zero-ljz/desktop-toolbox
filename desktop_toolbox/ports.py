"""One-shot lookup of bound TCP and UDP sockets on the toolbox host."""

import socket
import subprocess
import sys
import time
from datetime import datetime

import psutil


def _mac_sockets(protocol):
    # macOS exposes the system socket table to netstat without root. The PID
    # column varies between releases, and UDP leaves the state column blank.
    output = subprocess.check_output(
        ["/usr/sbin/netstat", "-anvlW", "-p", protocol], text=True, timeout=5,
    )
    families = {"4": "IPv4", "6": "IPv6", "46": "IPv4/IPv6"}
    pid_column = None
    for line in output.splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] == "Proto":
            header = line.replace("Local Address", "Local").replace("Foreign Address", "Foreign").split()
            if protocol == "udp" and "(state)" in header:
                header.remove("(state)")
            pid_column = header.index("pid") if "pid" in header else None
            continue
        family = families.get(fields[0].removeprefix(protocol))
        if not family or len(fields) < 6:
            continue
        address, _, port = fields[3].rpartition(".")
        if not address or not port.isdecimal() or int(port) == 0:
            continue
        state = fields[5] if protocol == "tcp" else "BOUND"
        pid = fields[pid_column] if pid_column is not None and pid_column < len(fields) else ""
        yield protocol.upper(), family, address, int(port), state, int(pid) if pid.isdecimal() else None


def _sockets():
    if sys.platform == "darwin":
        for protocol in ("tcp", "udp"):
            yield from _mac_sockets(protocol)
        return
    for conn in psutil.net_connections(kind="inet"):
        if not conn.laddr or not conn.laddr.port:
            continue
        tcp = conn.type == socket.SOCK_STREAM
        family = "IPv6" if conn.family == socket.AF_INET6 else "IPv4"
        yield ("TCP" if tcp else "UDP", family, conn.laddr.ip, conn.laddr.port,
               conn.status if tcp else "BOUND", conn.pid)


def _owner(pid, started):
    try:
        proc = psutil.Process(pid)
        created = proc.create_time()
        if created > started:
            return "原进程已退出", None
        return proc.name(), created
    except psutil.NoSuchProcess:
        return "原进程已退出", None
    except (psutil.AccessDenied, PermissionError):
        return "无权读取", None


def snapshot():
    started = time.time()
    rows = []
    owners = {}
    try:
        for protocol, family, address, port, state, pid in _sockets():
            if state == "TIME_WAIT":
                pid, name, created = None, "无所属进程", None
            elif pid and pid > 0:
                if pid not in owners:
                    owners[pid] = _owner(pid, started)
                name, created = owners[pid]
            else:
                pid, name, created = None, "归属不可见", None
            rows.append({"protocol": protocol, "family": family, "address": address, "port": port,
                         "state": state, "pid": pid, "name": name, "created": created})
    except (psutil.AccessDenied, PermissionError) as exc:
        raise ValueError("当前用户无权读取主机端口表。") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("读取主机端口表失败，请刷新重试。") from exc
    rows.sort(key=lambda row: (row["port"], row["protocol"], row["family"], row["address"], row["pid"] or 0))
    return {"rows": rows, "host": socket.gethostname(), "time": datetime.fromtimestamp(started).strftime("%H:%M:%S")}
