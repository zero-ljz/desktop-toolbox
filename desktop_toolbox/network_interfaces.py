"""Interface configuration and route selection on the toolbox host."""

import ipaddress
import json
import re
import shutil
import socket
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import dns.resolver
import psutil

from .process_env import external_environment


def command_args(name, *args):
    path = shutil.which(name)
    if not path and sys.platform != "win32":
        path = next((str(p) for root in ("/sbin", "/usr/sbin", "/usr/bin", "/bin")
                     if (p := Path(root, name)).is_file()), None)
    if not path:
        raise ValueError(f"系统缺少 {name}，请安装后重试。")
    return [path, *args]


def process_options():
    return dict(env={**external_environment(), "LC_ALL": "C"},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def output(name, *args, timeout=6):
    result = subprocess.run(command_args(name, *args), capture_output=True, timeout=timeout,
                            **process_options())
    if result.returncode:
        raise OSError(f"{name} 未能读取网络信息。")
    return result.stdout.decode("utf-8", "replace")


def ps_json(script):
    return json.loads(output("powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                             "[Console]::OutputEncoding=[Text.UTF8Encoding]::new();"
                             "$ErrorActionPreference='Stop';" + script, timeout=12))


def scoped_ip(value, interface):
    addr = ipaddress.ip_address(value)
    if addr.version == 6 and addr.is_link_local and not addr.scope_id:
        try:
            return f"{addr}%{socket.if_nametoindex(interface)}"
        except OSError:
            return f"{addr}%{interface}"
    return str(addr)


def ip_input(value):
    if not isinstance(value, str) or len(value) > 255:
        raise ValueError("请输入有效的 IPv4 或 IPv6 地址。")
    try:
        addr = ipaddress.ip_address(value.strip())
        if addr.version == 6 and addr.scope_id and not re.fullmatch(r"[\w.:-]+", addr.scope_id):
            raise ValueError()
        return str(addr)
    except ValueError:
        raise ValueError("请输入有效的 IPv4 或 IPv6 地址。") from None


def domain_input(value):
    if not isinstance(value, str) or len(value) > 254:
        raise ValueError("请输入有效的域名。")
    try:
        name = value.strip().encode("idna").decode("ascii")
    except UnicodeError:
        name = ""
    label = r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    if len(name.rstrip(".")) > 253 or not re.fullmatch(rf"{label}(?:\.{label})*\.?", name):
        raise ValueError("请输入域名或 IP 地址，例如 example.com。")
    return name


def route_for(target, addresses=None):
    target = ip_input(target)
    family, _, _, _, endpoint = socket.getaddrinfo(target, 9, type=socket.SOCK_DGRAM,
                                                    flags=socket.AI_NUMERICHOST)[0]
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.connect(endpoint)
            local = sock.getsockname()
    except OSError as exc:
        raise ValueError(f"系统找不到到 {target} 的可用路由。") from exc
    if addresses is None:
        addresses = psutil.net_if_addrs()
    candidates = [name for name, rows in addresses.items()
                  if any(a.family == family and a.address.split("%")[0] == local[0] for a in rows)]
    interface = candidates[0] if candidates else ""
    if len(local) == 4 and local[3]:
        try:
            interface = socket.if_indextoname(local[3])
        except OSError:
            pass
    return {"target": target, "source": local[0], "interface": interface}


def _default_routes(version):
    if sys.platform == "darwin":
        raw = output("netstat", "-rn", "-f", "inet" if version == 4 else "inet6")
        for line in raw.splitlines():
            fields = line.split()
            if len(fields) >= 4 and fields[0] == "default" and "G" in fields[2]:
                yield fields[3], fields[1]
    else:
        rows = json.loads(output("ip", "-j", f"-{version}", "route", "show", "default"))
        for row in sorted(rows, key=lambda route: route.get("metric", 0)):
            if row.get("dev") and row.get("gateway"):
                yield row["dev"], row["gateway"]


def gateways():
    by_interface = defaultdict(list)
    routes = []
    if sys.platform == "win32":
        try:
            rows = ps_json("ConvertTo-Json -Compress -InputObject @(Get-NetRoute "
                           "-DestinationPrefix '0.0.0.0/0','::/0' -ErrorAction SilentlyContinue | "
                           "Sort-Object RouteMetric | Select-Object InterfaceAlias,NextHop)")
            routes.extend((r["InterfaceAlias"], r["NextHop"]) for r in rows)
        except (ValueError, OSError, subprocess.TimeoutExpired):
            pass
    else:
        for version in (4, 6):
            try:
                routes.extend(_default_routes(version))
            except (ValueError, OSError, subprocess.TimeoutExpired):
                continue
    for name, gateway in routes:
        try:
            if not ipaddress.ip_address(gateway).is_unspecified:
                by_interface[name].append(scoped_ip(gateway, name))
        except ValueError:
            continue
    return by_interface


def _dns_config():
    by_interface = defaultdict(list)
    try:
        if sys.platform == "darwin":
            for block in re.split(r"resolver #\d+", output("scutil", "--dns")):
                iface = re.search(r"if_index\s*:\s*\d+\s+\(([^)]+)\)", block)
                if iface:
                    by_interface[iface[1]].extend(re.findall(r"nameserver\[\d+\]\s*:\s*(\S+)", block))
        elif sys.platform == "win32":
            for r in ps_json("ConvertTo-Json -Compress -InputObject @(Get-DnsClientServerAddress | "
                             "Select-Object InterfaceAlias,ServerAddresses)"):
                by_interface[r["InterfaceAlias"]].extend(r["ServerAddresses"] or [])
        else:
            for line in output("resolvectl", "dns").splitlines():
                match = re.match(r"Link \d+ \((.+)\):\s*(.*)", line)
                if match:
                    by_interface[match[1]].extend(match[2].split())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    try:
        system = [str(s) for s in dns.resolver.Resolver().nameservers]
    except (OSError, dns.exception.DNSException):
        system = []
    return by_interface, system


def snapshot():
    addresses = psutil.net_if_addrs()
    stats = psutil.net_if_stats()
    gateway_map = gateways()
    dns_interfaces, system_dns = _dns_config()
    defaults = []
    for target in ("192.0.2.1", "2001:db8::1"):
        try:
            defaults.append(route_for(target, addresses)["interface"])
        except (ValueError, OSError):
            pass
    interfaces = []
    for name, rows in addresses.items():
        ips, mac = [], ""
        for row in rows:
            if row.family not in (socket.AF_INET, socket.AF_INET6):
                if row.family == psutil.AF_LINK:
                    mac = row.address
                continue
            address = scoped_ip(row.address, name)
            prefix = None
            if row.netmask:
                prefix = int(ipaddress.ip_address(row.netmask.split("/")[0])).bit_count()
            subnet = str(ipaddress.ip_network((address.split("%")[0], prefix), strict=False)) if prefix is not None else ""
            ips.append({"ip": address, "prefix": prefix, "subnet": subnet})
        stat = stats.get(name)
        interfaces.append({"name": name, "up": bool(stat and stat.isup), "mac": mac, "ips": ips,
                           "default": name in defaults, "gateways": gateway_map[name],
                           "dns": list(dict.fromkeys(dns_interfaces[name])), "mtu": stat.mtu if stat else 0,
                           "speed": stat.speed if stat else 0})
    interfaces.sort(key=lambda i: (not i["default"], not i["up"], not i["ips"], i["name"]))
    return {"host": socket.gethostname(), "interfaces": interfaces, "dns": system_dns}
