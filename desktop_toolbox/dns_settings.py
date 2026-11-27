"""Read and update the configured DNS servers of a single host network service."""

import hashlib
import ipaddress
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

import psutil

from .network_interfaces import ip_input, process_options, ps_json


@dataclass(frozen=True)
class Profile:
    key: str
    interface: str
    label: str
    servers: tuple
    auto4: bool
    auto6: bool

    @property
    def version(self):
        data = [self.key, self.interface, self.servers, self.auto4, self.auto6]
        return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def _binary(name):
    if sys.platform == "win32":
        base = Path(os.environ["SystemRoot"]) / "System32"
        path = base / ("WindowsPowerShell/v1.0/powershell.exe" if name == "powershell" else name + ".exe")
        if path.is_file():
            return str(path)
    else:
        for root in ("/usr/bin", "/usr/sbin", "/bin", "/sbin"):
            path = Path(root, name)
            if path.is_file():
                return str(path)
    raise ValueError(f"系统未安装 {name}。")


def _run(args, timeout=None):
    try:
        result = subprocess.run(args, capture_output=True, timeout=timeout, **process_options())
    except subprocess.TimeoutExpired:
        raise ValueError("读取系统 DNS 配置超时。") from None
    encoding = "oem" if sys.platform == "win32" else "utf-8"
    out = result.stdout.decode(encoding, "replace")
    error = result.stderr.decode(encoding, "replace").strip()
    # Some networksetup failures return exit code zero and an error in stdout.
    if result.returncode or (Path(args[0]).name == "networksetup" and "** Error:" in out):
        raise ValueError(error or out.strip() or f"{Path(args[0]).name} 执行失败（{result.returncode}）。")
    return out


def _mac_admin(commands):
    if os.geteuid() == 0:
        for args in commands:
            _run(args)
        return
    script = " && ".join(shlex.join(args) for args in commands)
    response = _run([_binary("osascript"), "-e", "on run argv", "-e",
                     "do shell script (item 1 of argv) with administrator privileges", "-e", "end run", script])
    if "** Error:" in response:
        raise ValueError(response.strip())


def _windows_admin(script):
    executable = _binary("powershell")
    # The child action consists of fixed cmdlets, a validated adapter GUID and IP literals.
    action = "$ErrorActionPreference='Stop';try {" + script + "} catch {exit 1}"
    arguments = "-NoProfile -NonInteractive -Command \"" + action + "\""
    quoted = "'" + arguments.replace("'", "''") + "'"
    launcher = ("$ErrorActionPreference='Stop';"
                "if (([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent())"
                ".IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {" + action + ";exit};"
                "$p=Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') -Verb RunAs "
                "-PassThru -Wait -ArgumentList " + quoted + ";exit $p.ExitCode")
    _run([executable, "-NoProfile", "-NonInteractive", "-Command", launcher])


def _linux_action(args):
    try:
        _run(args)
    except ValueError as exc:
        reason = str(exc).lower()
        if os.geteuid() == 0 or not any(word in reason for word in
                ("permission", "denied", "authorized", "authentication", "not permitted", "privilege")):
            raise
        _run([_binary("pkexec"), *args])


def flush_cache():
    if sys.platform == "darwin":
        _mac_admin([[_binary("dscacheutil"), "-flushcache"], [_binary("killall"), "-HUP", "mDNSResponder"]])
    elif sys.platform == "win32":
        try:
            _run([_binary("ipconfig"), "/flushdns"])
        except ValueError:
            _windows_admin("Clear-DnsClientCache")
    else:
        # Both daemons can be active. Only flush the host caches that are running.
        found = False
        if Path("/run/systemd/resolve/io.systemd.Resolve").exists() or Path("/run/systemd/resolve/stub-resolv.conf").exists():
            _linux_action([_binary("resolvectl"), "flush-caches"])
            found = True
        if Path("/run/nscd/socket").exists():
            _linux_action([_binary("nscd"), "-i", "hosts"])
            found = True
        if not found:
            raise ValueError("未检测到运行中的 systemd-resolved 或 nscd 缓存服务。")


def _servers(values):
    if not isinstance(values, (list, tuple)):
        raise ValueError("请按顺序填写 DNS 服务器 IP。")
    result = []
    for value in values:
        ip = ip_input(value)
        addr = ipaddress.ip_address(ip)
        if addr.is_unspecified or addr.is_multicast or ip == "255.255.255.255":
            raise ValueError(f"{ip} 不是可用的 DNS 服务器地址。")
        if ip not in result:
            result.append(ip)
    return tuple(result)


def _mac_profile(interface):
    tool = _binary("networksetup")
    services = []
    name = None
    for line in _run([tool, "-listnetworkserviceorder"], 8).splitlines():
        match = re.match(r"^\(\d+\) (.+)$", line)
        if match:
            name = match[1]
        elif line.startswith("(Hardware Port:"):
            if line.endswith(f", Device: {interface})") and name:
                services.append(name)
            name = None
        elif line.startswith("("):
            name = None
    if len(services) != 1:
        raise ValueError("此网卡没有唯一的可编辑网络服务，请在系统网络设置中查看。")
    name = services[0]
    lines = _run([tool, "-getdnsservers", name], 8).strip()
    addresses = () if lines.startswith("There aren't any DNS Servers set on ") else _servers(lines.splitlines())
    return Profile(name, interface, name, addresses, not addresses, not addresses)


def _windows_profile(interface):
    script = r"""
    $rows = foreach ($a in Get-NetAdapter -IncludeHidden) {
      $g = ([guid]$a.InterfaceGuid).ToString('B')
      $lists = foreach ($svc in 'Tcpip','Tcpip6') {
        $path = "HKLM:\SYSTEM\CurrentControlSet\Services\$svc\Parameters\Interfaces\$g"
        if (Test-Path -LiteralPath $path) { (Get-ItemProperty -LiteralPath $path).NameServer -join ',' }
        else { '' }
      }
      [pscustomobject]@{name=$a.Name; guid=$g; v4=$lists[0]; v6=$lists[1]}
    }
    ConvertTo-Json -Compress -InputObject @($rows)
    """
    for row in ps_json(script):
        if row["name"] == interface:
            values = _servers([v for field in ("v4", "v6") for v in re.split(r"[,;\s]+", row[field] or "") if v])
            return Profile(str(uuid.UUID(row["guid"])), interface, interface, values,
                           not any(":" not in ip for ip in values), not any(":" in ip for ip in values))
    raise ValueError("Windows 未找到该网卡。")


def _nm_profile(interface):
    nmcli = _binary("nmcli")
    key = _run([nmcli, "-g", "GENERAL.CON-UUID", "device", "show", interface], 8).strip()
    try:
        key = str(uuid.UUID(key))
    except ValueError:
        raise ValueError("此网卡没有活动的 NetworkManager 连接。") from None
    fields = "ipv4.dns,ipv4.ignore-auto-dns,ipv6.dns,ipv6.ignore-auto-dns"
    lines = _run([nmcli, "-e", "no", "-g", fields, "connection", "show", "uuid", key], 8).splitlines()
    if len(lines) != 4 or lines[1] not in ("yes", "no") or lines[3] not in ("yes", "no"):
        raise ValueError("无法读取该连接的 DNS 获取方式。")
    values = _servers([v for ips in (lines[0], lines[2]) for v in re.split(r"[,\s]+", ips) if v])
    return Profile(key, interface, interface, values, lines[1] == "no", lines[3] == "no")


def _read(interface):
    if not isinstance(interface, str) or interface not in psutil.net_if_addrs():
        raise ValueError("网卡已更换，请刷新网卡。")
    if sys.platform == "darwin":
        return _mac_profile(interface)
    if sys.platform == "win32":
        return _windows_profile(interface)
    return _nm_profile(interface)


def _write(profile):
    if sys.platform == "darwin":
        _mac_admin([[_binary("networksetup"), "-setdnsservers", profile.key, *(profile.servers or ("Empty",))]])
        return
    if sys.platform == "win32":
        guid = str(uuid.UUID(profile.key))
        script = ("$a=Get-NetAdapter -IncludeHidden | Where-Object { $_.InterfaceGuid -eq [guid]'"
                  + guid + "' };if (!$a) {throw 'Adapter unavailable'};")
        for family in (4, 6):
            values = [ip for ip in profile.servers if ipaddress.ip_address(ip).version == family]
            args = "-ServerAddresses @(" + ",".join("'" + ip + "'" for ip in values) + ")" if values else "-ResetServerAddresses"
            script += (f"Get-DnsClientServerAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv{family} | "
                       f"Set-DnsClientServerAddress {args};")
        _windows_admin(script)
        return
    nmcli = _binary("nmcli")
    args = [nmcli, "connection", "modify", "uuid", profile.key]
    for family, auto in ((4, profile.auto4), (6, profile.auto6)):
        servers = [ip for ip in profile.servers if ipaddress.ip_address(ip).version == family]
        args.extend([f"ipv{family}.dns", ",".join(servers), f"ipv{family}.ignore-auto-dns", "no" if auto else "yes"])
    _linux_action(args)
    _linux_action([nmcli, "device", "reapply", profile.interface])


class DnsSettings:
    def __init__(self):
        self._lock = threading.Lock()
        self._undo = {}

    def _view(self, profile):
        entry = self._undo.get((profile.interface, profile.key))
        return {"label": profile.label, "servers": list(profile.servers), "auto4": profile.auto4,
                "auto6": profile.auto6, "version": profile.version, "canUndo": bool(entry and entry[1] == profile)}

    def get(self, interface):
        with self._lock:
            return self._view(_read(interface))

    def change(self, interface, version, action, servers):
        with self._lock:
            previous = _read(interface)
            if previous.version != version:
                raise ValueError("网卡 DNS 配置已变化，请重新打开编辑器。")
            key = (interface, previous.key)
            if action == "undo":
                entry = self._undo.get(key)
                if not entry or entry[1] != previous:
                    raise ValueError("当前配置没有可撤销的修改。")
                new = entry[0]
            elif action == "auto":
                new = replace(previous, servers=(), auto4=True, auto6=True)
            elif action == "manual":
                values = _servers(servers)
                if not values:
                    raise ValueError("请至少填写一个 DNS 服务器 IP。")
                auto4 = auto6 = False
                if sys.platform != "darwin":
                    # Windows and NetworkManager store ordered lists per address family.
                    values = tuple(sorted(values, key=lambda ip: ":" in ip))
                    auto4 = not any(":" not in ip for ip in values)
                    auto6 = not any(":" in ip for ip in values)
                new = replace(previous, servers=values, auto4=auto4, auto6=auto6)
            else:
                raise ValueError("未知的 DNS 设置操作。")
            if previous == new:
                return self._view(previous)
            try:
                _write(new)
                if _read(interface) != new:
                    raise ValueError("系统回读的 DNS 配置与请求不一致。")
            except (ValueError, OSError) as exc:
                # A per-family write or NetworkManager reapply can fail after saving changes.
                try:
                    current = _read(interface)
                    if current.key == previous.key and current != previous:
                        try:
                            _write(previous)
                            if _read(interface) != previous:
                                raise ValueError("配置回读不一致")
                        except (ValueError, OSError):
                            remaining = _read(interface)
                            if remaining.key == previous.key and remaining != previous:
                                self._undo[key] = previous, remaining
                            raise
                except (ValueError, OSError) as rollback:
                    raise ValueError(f"{exc}；恢复原配置失败（{rollback}），请重新读取网卡配置。") from exc
                raise
            if action == "undo":
                self._undo.pop(key, None)
            else:
                self._undo[key] = previous, new
            return self._view(new)
