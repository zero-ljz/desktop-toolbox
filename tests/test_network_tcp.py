import asyncio
import errno
import socket
import threading
import time
import unittest
from unittest.mock import patch

from desktop_toolbox import network, network_tcp


class TcpDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tool = network.NetworkTool()
        self.addCleanup(self.tool._close)

    def finished(self):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status = self.tool.status()
            if status["stage"] not in ("running", "stopping"):
                return status
            time.sleep(.01)
        self.fail("TCP diagnostic did not finish")

    def test_real_loopback_connections(self):
        for family, ip in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
            if family == socket.AF_INET6 and not socket.has_ipv6:
                continue
            with self.subTest(ip=ip), socket.socket(family) as server:
                try:
                    server.bind((ip, 0))
                except OSError as exc:
                    if family == socket.AF_INET6 and exc.errno == errno.EADDRNOTAVAIL:
                        continue
                    raise
                port = str(server.getsockname()[1])
                server.listen()
                self.tool.start("tcp", ip, ports=port)
                state = self.finished()
                self.assertEqual((state["stage"], state["ip"], state["tcp"]["checked"]), ("done", ip, 1))
                self.assertEqual(state["tcp"]["rows"][0]["status"], "connected")
                self.assertGreaterEqual(state["tcp"]["rows"][0]["ms"], 0)
                server.close()
                self.tool.start("tcp", ip, ports=port)
                refused = self.finished()
                self.assertEqual(refused["tcp"]["rows"][0]["status"], "refused")

    def test_full_range_and_sorted_filtered_pages(self):
        async def connect(family, endpoint):
            if endpoint[1] == 1:
                await asyncio.sleep(.001)  # Complete after later ports.
            return ("connected", 1.25, "") if endpoint[1] % 1000 == 0 else ("refused", None, "")

        with patch.object(network_tcp, "_connect", connect):
            self.tool.start("tcp", "127.0.0.1", ports="1-65535")
            status = self.finished()["tcp"]
        self.assertEqual((status["checked"], status["counts"]["connected"]), (65535, 65))
        self.assertEqual([r["port"] for r in status["rows"]], list(range(1, 51)))
        filtered = self.tool.status(2, True)["tcp"]
        self.assertEqual(filtered["pages"], 2)
        self.assertEqual([r["port"] for r in filtered["rows"]], list(range(51000, 65001, 1000)))
        self.assertEqual(self.tool.status(99999)["tcp"]["rows"][-1]["port"], 65535)
        self.assertEqual(network_tcp.port_range(" 65535 – 65535 "), (65535, 65535))
        for ports in ["", "0", "65536", "10-9", "80,443", "1-65536", None]:
            with self.subTest(ports=ports), self.assertRaises(ValueError):
                self.tool.start("tcp", "127.0.0.1", ports=ports)
        self.assertEqual(self.tool.status(2, True)["tcp"], filtered)

    def test_stop_keeps_partial_results_and_cancels_pending_connections(self):
        ready = threading.Event()
        pending = set()

        async def connect(family, endpoint):
            port = endpoint[1]
            if port == 1:
                return "connected", .5, ""
            pending.add(port)
            if len(pending) == network_tcp.CONCURRENCY:
                ready.set()
            try:
                await asyncio.Future()
            finally:
                pending.remove(port)

        with patch.object(network_tcp, "_connect", connect):
            job = self.tool.start("tcp", "127.0.0.1", ports="1-65535")
            self.assertTrue(ready.wait(2))
            self.assertEqual(self.tool.status()["tcp"]["checked"], 1)
            self.tool.stop(job["id"])
            stopped = self.finished()
        self.assertFalse(pending)
        self.assertEqual(stopped["stage"], "stopped")
        self.assertEqual([r["port"] for r in stopped["tcp"]["rows"]], [1])
        with patch.object(network, "_resolve", side_effect=ValueError("系统无法解析 test.invalid。")):
            self.tool.start("tcp", "test.invalid", ports="443")
            failed = self.finished()
        self.assertEqual(failed["stage"], "error")
        self.assertIn("解析", failed["error"])
        self.assertEqual(failed["tcp"]["checked"], 0)

    def test_timeout_and_unreachable_are_distinct(self):
        async def check():
            loop = asyncio.get_running_loop()
            for error, expected in [(TimeoutError(), "timeout"), (OSError(errno.ENETUNREACH, "route"), "unreachable"),
                                    (PermissionError(errno.EACCES, "denied"), "error")]:
                with patch.object(loop, "sock_connect", side_effect=error):
                    status, ms, detail = await network_tcp._connect(socket.AF_INET, ("127.0.0.1", 443))
                self.assertEqual(status, expected)
                self.assertIsNone(ms)
                if expected == "error":
                    self.assertIn("denied", detail)

        asyncio.run(check())
