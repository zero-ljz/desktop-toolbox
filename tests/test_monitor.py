import json
import socket
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from desktop_toolbox import monitor


class MonitorTests(unittest.TestCase):
    def test_unavailable_counters_preserve_the_rest_of_the_snapshot(self):
        with (
            patch.object(monitor, "_tcp_counts", side_effect=PermissionError),
            patch.object(monitor.psutil, "disk_io_counters", return_value=None),
            patch.object(monitor.psutil, "cpu_percent", return_value=0.0),
            patch.object(monitor, "network_addresses", return_value=[]),
        ):
            data = json.loads(json.dumps(monitor.snapshot()))
        self.assertEqual(data["cpu_usage"], 0.0)
        self.assertGreater(data["memory"]["total"], 0)
        for key in ("disk_io", "tcp4_connection_count", "tcp6_connection_count", "ip_address"):
            self.assertIsNone(data[key])

    def test_macos_socket_table_includes_listeners_and_dual_stack_sockets(self):
        output = b"Proto Recv-Q Send-Q\ntcp4  0 0 LISTEN\ntcp6  0 0 LISTEN\ntcp46 0 0 LISTEN\n"
        with (
            patch.object(monitor.sys, "platform", "darwin"),
            patch.object(monitor.subprocess, "check_output", return_value=output),
        ):
            self.assertEqual(monitor._tcp_counts(), (1, 2))

    def test_windows_counts_both_families_in_one_query(self):
        sockets = [SimpleNamespace(family=socket.AF_INET6), SimpleNamespace(family=socket.AF_INET6)]
        with (
            patch.object(monitor.sys, "platform", "win32"),
            patch.object(monitor.psutil, "net_connections", return_value=sockets) as read,
        ):
            self.assertEqual(monitor._tcp_counts(), (0, 2))
            read.assert_called_once_with(kind="tcp")
