import socket
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from desktop_toolbox import ports


class PortTests(unittest.TestCase):
    def test_mac_columns_and_bound_addresses(self):
        header = "Proto Recv-Q Send-Q Local Address Foreign Address (state) rhiwat shiwat pid epid"
        tcp = header + """
tcp4  0 0 127.0.0.1.8080  *.*                LISTEN      12 13   47 0
tcp6  0 0 fe80::1%en0.443 fe80::1%en0.8080   ESTABLISHED 12 13   47 0
tcp4  0 0 127.0.0.1.8080  127.0.0.1.55000    TIME_WAIT   12 13   47 0
"""
        udp = header.replace("rhiwat", "rxbytes txbytes rhiwat") + """
udp46 0 0 *.8080 *.* 12 13 14 15 47 0
udp4  0 0 *.*    *.* 12 13 14 15 47 0
"""
        with (
            patch.object(ports.sys, "platform", "darwin"),
            patch.object(ports.subprocess, "check_output", side_effect=[tcp, udp]),
            patch.object(ports, "_owner", return_value=("worker", 12)) as owner,
        ):
            rows = ports.snapshot()["rows"]
        self.assertEqual([(r["port"], r["address"], r["family"]) for r in rows], [
            (443, "fe80::1%en0", "IPv6"), (8080, "127.0.0.1", "IPv4"),
            (8080, "127.0.0.1", "IPv4"), (8080, "*", "IPv4/IPv6"),
        ])
        self.assertEqual([(r["state"], r["pid"]) for r in rows],
                         [("ESTABLISHED", 47), ("TIME_WAIT", None), ("LISTEN", 47), ("BOUND", 47)])
        owner.assert_called_once()

    def test_psutil_keeps_local_endpoint_when_owner_is_inaccessible(self):
        addr = SimpleNamespace(ip="::1", port=42001)
        conn = SimpleNamespace(laddr=addr, raddr=SimpleNamespace(ip="::1", port=8080),
                               type=socket.SOCK_STREAM, family=socket.AF_INET6, status="ESTABLISHED", pid=48)
        with (
            patch.object(ports.sys, "platform", "win32"),
            patch.object(ports.psutil, "net_connections", return_value=[conn]) as read,
            patch.object(ports.psutil, "Process", side_effect=ports.psutil.AccessDenied(48)),
        ):
            row, = ports.snapshot()["rows"]
            read.assert_called_once_with(kind="inet")
        self.assertEqual((row["port"], row["pid"], row["name"], row["created"]), (42001, 48, "无权读取", None))

    def test_owner_started_after_socket_snapshot_is_not_linked(self):
        with patch.object(ports.psutil, "Process") as process:
            process.return_value.create_time.return_value = 22
            self.assertEqual(ports._owner(48, 21), ("原进程已退出", None))
