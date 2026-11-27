"""Compare host address resolution and DNS records from selected resolvers."""

import socket
import time
from concurrent.futures import ThreadPoolExecutor

import dns.exception
import dns.resolver

from .network_interfaces import domain_input, ip_input


def _lookup(name, kind, server, system):
    start = time.monotonic()
    values, ttl, error, used = [], None, "", ""
    try:
        if system and kind in ("A", "AAAA"):
            family = socket.AF_INET if kind == "A" else socket.AF_INET6
            rows = socket.getaddrinfo(name, None, family, socket.SOCK_STREAM)
            values = list(dict.fromkeys(row[4][0] for row in rows))
        else:
            resolver = dns.resolver.Resolver(configure=not server)
            if server:
                resolver.nameservers = [server]
            answer = resolver.resolve(name, kind, lifetime=4, search=False)
            values = [r.to_text() for r in answer]
            used, ttl = answer.nameserver, answer.rrset.ttl
    except socket.gaierror as exc:
        if exc.errno in {socket.EAI_NONAME, getattr(socket, "EAI_NODATA", None)}:
            error = "系统未返回此类型的地址"
        else:
            error = "系统地址解析失败"
    except dns.resolver.NXDOMAIN:
        error = "域名不存在（NXDOMAIN）"
    except dns.resolver.NoAnswer:
        error = "没有此类型记录（NODATA）"
    except dns.exception.Timeout:
        error = "DNS 查询超时"
    except (OSError, dns.exception.DNSException) as exc:
        error = f"DNS 查询失败（{exc}）"
    return {"source": "系统地址解析" if system and kind != "CNAME" else server or "默认 DNS",
            "server": used, "type": kind, "values": values, "ttl": ttl, "error": error,
            "ms": round((time.monotonic() - start) * 1000, 1)}


def system_lookup(domain, kind):
    return _lookup(domain, kind, None, True)


def lookup(domain, kind="A", server=""):
    name = domain_input(domain)
    if kind not in ("A", "AAAA", "CNAME"):
        raise ValueError("请选择 A、AAAA 或 CNAME。")
    server = ip_input(server) if server else ""
    sources = [(None, True)] if kind == "CNAME" else [(None, True), (None, False)]
    if server:
        sources.append((server, False))
    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        results = [pool.submit(_lookup, name, kind, ip, system) for ip, system in sources]
        return {"domain": name, "rows": [future.result() for future in results]}
