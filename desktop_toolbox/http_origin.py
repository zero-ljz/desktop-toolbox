"""Browser origin helpers shared by the independent HTTP listeners."""

import re
from ipaddress import IPv6Address
from urllib.parse import urlsplit

DEFAULT_PORT = {"http": 80, "https": 443}


def browser_authority(value, scheme):
    match = re.fullmatch(r"([a-z0-9][a-z0-9.-]*|\[[0-9a-f:.]+\])(?::([0-9]+))?", value.lower())
    if not match:
        raise ValueError("无效的主机名或端口。")
    host, port_text = match.groups()
    if host.startswith("["):
        host = f"[{IPv6Address(host[1:-1])}]"
    if port_text is None:
        return host
    port = int(port_text)
    if not 1 <= port <= 65535:
        raise ValueError("无效的端口。")
    return host if port == DEFAULT_PORT[scheme] else f"{host}:{port}"


def parse_public_url(value):
    """Return the browser's scheme and authority for a configured access URL."""
    value = value.strip()
    error = "对外网址须为 HTTP 或 HTTPS 的域名或 IP 地址，可带端口，不可带路径、查询参数或片段。"
    if any(char.isspace() or ord(char) < 32 for char in value) or "?" in value or "#" in value:
        raise ValueError(error)
    try:
        url = urlsplit(value)
        if url.scheme not in DEFAULT_PORT or url.path not in ("", "/"):
            raise ValueError(error)
        return url.scheme, browser_authority(url.netloc, url.scheme)
    except ValueError as exc:
        raise ValueError(error) from exc
