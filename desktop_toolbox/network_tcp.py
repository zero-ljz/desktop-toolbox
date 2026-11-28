"""TCP connection checks for one resolved host."""

import asyncio
import errno
import re
import socket
import threading
import time
from itertools import islice


CONCURRENCY = 16
CONNECT_TIMEOUT = 2
PAGE_SIZE = 50


def port_range(value):
    match = None
    if isinstance(value, str) and len(value) <= 32:
        match = re.fullmatch(r"([0-9]{1,5})(?:\s*[-–]\s*([0-9]{1,5}))?", value.strip())
    if match:
        first = int(match[1])
        last = int(match[2] or match[1])
        if 1 <= first <= last <= 65535:
            return first, last
    raise ValueError("请输入 1 至 65535 的端口号或从小到大的范围，例如 443 或 8000-8010。")


async def _connect(family, endpoint):
    loop = asyncio.get_running_loop()
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.setblocking(False)
        start = time.monotonic()
        try:
            async with asyncio.timeout(CONNECT_TIMEOUT):
                await loop.sock_connect(sock, endpoint)
        except TimeoutError:
            return "timeout", None, ""
        except OSError as exc:
            winerror = getattr(exc, "winerror", None)
            if exc.errno == errno.ECONNREFUSED or winerror in (1225, 10061):
                return "refused", None, ""
            if exc.errno == errno.ETIMEDOUT or winerror in (121, 10060):
                return "timeout", None, ""
            if exc.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH) or winerror in (1231, 1232, 10051, 10065):
                return "unreachable", None, ""
            return "error", None, str(exc)
        # A loopback connection can select its own destination as its ephemeral port.
        if sock.getsockname() == endpoint:
            return "error", None, "本地临时端口与目标重合，请重新检测。"
        return "connected", round((time.monotonic() - start) * 1000, 2), ""


class TcpPortCheck:
    def __init__(self, first, last):
        self.first, self.last = first, last
        self._lock = threading.Lock()
        self._rows = [None] * (last - first + 1)
        self._counts = dict.fromkeys(("connected", "refused", "timeout", "unreachable", "error"), 0)

    async def run(self, ip, cancel):
        family, _, _, _, address = socket.getaddrinfo(ip, 0, type=socket.SOCK_STREAM, flags=socket.AI_NUMERICHOST)[0]
        ports = iter(range(self.first, self.last + 1))

        async def worker():
            for port in ports:
                if cancel.is_set():
                    return
                status, ms, detail = await _connect(family, (address[0], port, *address[2:]))
                row = {"port": port, "status": status, "ms": ms, "detail": detail}
                with self._lock:
                    self._rows[port - self.first] = row
                    self._counts[status] += 1

        workers = asyncio.gather(*(worker() for _ in range(min(CONCURRENCY, len(self._rows)))))
        while not cancel.is_set():
            done, _ = await asyncio.wait([workers], timeout=0.1)
            if done:
                return workers.result()
        workers.cancel()
        try:
            await workers
        except asyncio.CancelledError:
            pass

    def snapshot(self, page, connected_only):
        if type(page) is not int or page < 1 or type(connected_only) is not bool:
            raise ValueError("端口结果分页参数无效。")
        with self._lock:
            checked = sum(self._counts.values())
            connected_only = connected_only and len(self._rows) > 1
            matches = self._counts["connected"] if connected_only else checked
            pages = max(1, (matches + PAGE_SIZE - 1) // PAGE_SIZE)
            page = min(page, pages)
            rows = (r for r in self._rows if r and (not connected_only or r["status"] == "connected"))
            offset = (page - 1) * PAGE_SIZE
            end = min(page * PAGE_SIZE, matches)
            return {"first": self.first, "last": self.last, "total": len(self._rows), "checked": checked,
                    "counts": self._counts.copy(), "page": page, "pages": pages, "connectedOnly": connected_only,
                    "rows": [r.copy() for r in islice(rows, offset, end)]}
