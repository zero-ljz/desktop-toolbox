"""Discover known neighbours and advertised services on a selected interface."""

import ipaddress
import json
import queue
import re
import subprocess
import sys
import time
from urllib.parse import quote

from zeroconf import IPVersion, ServiceBrowser, ServiceStateChange, Zeroconf

from .network_interfaces import output, ps_json, scoped_ip, snapshot

SERVICES = {"_http": "HTTP", "_https": "HTTPS", "_ipp": "IPP 打印", "_ipps": "IPPS 打印",
            "_smb": "SMB 文件共享", "_airplay": "AirPlay", "_googlecast": "Google Cast",
            "_workstation": "工作站", "_ssh": "SSH"}


def _neighbors(name, notes):
    if sys.platform == "win32":
        rows = ps_json("ConvertTo-Json -Compress -InputObject @(Get-NetNeighbor | "
                       "Where-Object {$_.State -notin 'Incomplete','Unreachable'} | "
                       "Select-Object InterfaceAlias,IPAddress,LinkLayerAddress)")
        return [(r["IPAddress"], r["LinkLayerAddress"]) for r in rows if r["InterfaceAlias"] == name]
    if sys.platform != "darwin":
        rows = json.loads(output("ip", "-j", "neigh", "show", "dev", name))
        return [(r["dst"], r["lladdr"]) for r in rows if r.get("lladdr")]
    entries = []
    for command in ("arp", "ndp"):
        try:
            lines = output(command, "-an").splitlines()
        except (ValueError, OSError, subprocess.TimeoutExpired):
            notes.append(f"无法读取 {command} 邻居表。")
            continue
        for line in lines:
            if command == "arp":
                match = re.search(r"\(([^)]+)\) at (\S+) on (\S+)", line)
                if match and match[3] == name:
                    entries.append((match[1], match[2]))
            else:
                fields = line.split()
                if len(fields) >= 3 and fields[2] == name:
                    entries.append((fields[0], fields[1]))
    return entries


def _announcements(interface):
    ips = [a["ip"] for a in interface["ips"]]
    choices = [ip for ip in ips if ":" not in ip][:1]
    ipv6 = next((ip for ip in ips if ":" in ip), None)
    if ipv6:
        choices.append(ipv6)
    version = IPVersion.V4Only
    if ipv6:
        version = IPVersion.All if len(choices) > 1 else IPVersion.V6Only
    changes = queue.Queue()
    def changed(zeroconf, service_type, name, state_change):
        if state_change == ServiceStateChange.Added:
            changes.put((service_type, name))

    with Zeroconf(interfaces=choices, ip_version=version) as zc:
        browser = ServiceBrowser(zc, [kind + "._tcp.local." for kind in SERVICES], handlers=[changed])
        try:
            deadline = time.monotonic() + 3
            while (remaining := deadline - time.monotonic()) > 0:
                try:
                    kind, name = changes.get(timeout=remaining)
                except queue.Empty:
                    break
                info = zc.get_service_info(kind, name, timeout=min(600, int(remaining * 1000)))
                if info and info.server:
                    yield kind.split(".")[0], info
        finally:
            browser.cancel()


def discover(name):
    config = snapshot()
    iface = next((i for i in config["interfaces"] if i["name"] == name and i["up"] and i["ips"]), None)
    if not iface:
        raise ValueError("网卡已断开或没有可用地址，请刷新网卡。")
    devices, notes = [], []

    def merge(ips, source, mac="", label="", role="", service="", url=""):
        ips = list(dict.fromkeys(scoped_ip(ip.split("%")[0], name) for ip in ips))
        if not ips:
            return
        mac = mac.lower().replace("-", ":") if mac else ""
        if mac and re.fullmatch(r"(?:[0-9a-f]{1,2}:){5}[0-9a-f]{1,2}", mac):
            mac = ":".join(part.zfill(2) for part in mac.split(":"))
        else:
            mac = ""
        matches = [row for row in devices if set(ips).intersection(row["ips"]) or mac and mac == row["mac"]]
        device = matches[0] if matches else {"name": "", "ips": [], "mac": "", "sources": [], "roles": [],
                                              "services": [], "urls": [], "seen": 0}
        if not matches:
            devices.append(device)
        for other in matches[1:]:
            for key in ("ips", "sources", "roles", "services", "urls"):
                device[key].extend(item for item in other[key] if item not in device[key])
            device["mac"] = device["mac"] or other["mac"]
            device["name"] = device["name"] or other["name"]
            devices.remove(other)
        device["name"] = device["name"] or label
        device["mac"] = device["mac"] or mac
        for key, values in (("ips", ips), ("sources", [source]), ("roles", [role]),
                            ("services", [service]), ("urls", [url])):
            device[key].extend(v for v in values if v and v not in device[key])
        device["seen"] = int(time.time())

    merge([a["ip"] for a in iface["ips"]], "网卡配置", iface["mac"], config["host"], "本机")
    for ip in iface["gateways"]:
        merge([ip], "路由表", role="网关")
    try:
        for ip, mac in _neighbors(name, notes):
            try:
                addr = ipaddress.ip_address(ip)
                if addr.is_multicast or addr.is_unspecified or not mac or mac.startswith("("):
                    continue
                if mac.lower().replace("-", ":") in ("ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00"):
                    continue
                merge([ip], "IPv6 邻居表" if addr.version == 6 else "ARP", mac)
            except ValueError:
                continue
    except (ValueError, OSError, subprocess.TimeoutExpired):
        notes.append("系统邻居表暂不可用。")
    try:
        for kind, info in _announcements(iface):
            ips = [ip for ip in info.parsed_addresses() if not ipaddress.ip_address(ip).is_multicast
                   and not ipaddress.ip_address(ip).is_unspecified]
            url = ""
            if kind in ("_http", "_https") and ips and info.port:
                # Link-local IPv6 URLs with a zone are not portable across client browsers.
                host = next((ip for ip in ips if ":" not in ip or not ipaddress.ip_address(ip).is_link_local), "")
                if host:
                    host = f"[{host}]" if ":" in host else host
                    path = (info.properties.get(b"path") or b"").decode("utf-8", "replace")
                    url = f"{kind[1:]}://{host}:{info.port}/" + quote(path.lstrip("/"), safe="/")
            merge(ips, "mDNS", label=info.server.removesuffix(".local.").rstrip("."),
                  service=f"{SERVICES[kind]} · {info.port}", url=url)
    except (OSError, RuntimeError, ValueError, IndexError) as exc:
        notes.append(f"此网卡的 mDNS 服务发现不可用（{exc}）。")
    for device in devices:
        device["ips"].sort(key=lambda ip: (":" in ip, ipaddress.ip_address(ip).is_link_local, ip))
    return {"devices": devices, "notes": notes}
