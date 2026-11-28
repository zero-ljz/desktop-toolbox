import json
import os
import socket
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from desktop_toolbox import monitor


class MonitorTests(unittest.TestCase):
    def test_macos_disk_usage_includes_volumes_sharing_the_startup_container(self):
        root_volume = {"total": 1024, "used": 64, "free": 320, "percent": 16.7}
        with (
            patch.object(monitor.sys, "platform", "darwin"),
            patch.object(monitor, "_counters", return_value=root_volume) as read,
        ):
            disk = monitor._system_disk_usage()
        read.assert_called_once_with(monitor.psutil.disk_usage, "/")
        self.assertEqual(disk, {"total": 1024, "used": 704, "free": 320, "percent": 68.8})

    def test_process_sample_uses_shared_interval_and_keeps_partial_rows(self):
        proc = Mock(pid=12)
        proc.as_dict.return_value = {
            "name": "worker", "create_time": 32.5, "cpu_percent": 150, "memory_info": None,
        }
        gone = Mock(pid=13)
        gone.as_dict.side_effect = monitor.psutil.NoSuchProcess(13)
        with (
            patch.object(monitor.psutil, "pids", return_value=[12, 13]),
            patch.object(monitor.psutil, "Process", side_effect=[proc, gone]),
            patch.object(monitor, "_identity", return_value={"cpu_threads": 4}),
            patch.object(monitor.psutil, "cpu_percent", return_value=15),
        ):
            self.assertNotIn("processes", monitor.snapshot())
            proc.cpu_percent.assert_not_called()
            row, = monitor.snapshot(True)["processes"]
            proc.cpu_percent.assert_called_once_with()
        self.assertEqual((row["name"], row["cpu"], row["memory"]), ("worker", 37.5, None))

    def test_only_the_selected_process_instance_can_be_terminated(self):
        with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"]) as child:
            try:
                with patch.object(monitor.psutil, "pids", return_value=[child.pid]):
                    row, = monitor.snapshot(True)["processes"]
                with self.assertRaisesRegex(ValueError, "PID"):
                    monitor.terminate_process(child.pid, row["created"] - 1)
                self.assertIsNone(child.poll())
                monitor.terminate_process(child.pid, row["created"])
                child.wait(timeout=5)
                with self.assertRaisesRegex(ValueError, "已退出"):
                    monitor.terminate_process(child.pid, row["created"])
            finally:
                if child.poll() is None:
                    child.kill()

    def test_protected_pids_and_permission_denials(self):
        with patch.object(monitor.psutil, "Process") as process:
            for pid in (0, 1, -1, os.getpid()):
                with self.subTest(pid=pid), self.assertRaises(ValueError):
                    monitor.terminate_process(pid, 47)
            process.assert_not_called()
            process.return_value.create_time.return_value = 47
            process.return_value.terminate.side_effect = monitor.psutil.AccessDenied(24)
            with self.assertRaisesRegex(ValueError, "权限"):
                monitor.terminate_process(24, 47)

    def test_unavailable_counters_preserve_the_rest_of_the_snapshot(self):
        with (
            patch.object(monitor, "_tcp_counts", side_effect=PermissionError),
            patch.object(monitor.psutil, "disk_usage", side_effect=OSError),
            patch.object(monitor.psutil, "disk_io_counters", return_value=None),
            patch.object(monitor.psutil, "cpu_percent", return_value=0.0),
            patch.object(monitor, "network_addresses", return_value=[]),
        ):
            data = json.loads(json.dumps(monitor.snapshot()))
        self.assertEqual(data["cpu_usage"], 0.0)
        self.assertGreater(data["memory"]["total"], 0)
        for key in ("disk", "disk_io", "tcp4_connection_count", "tcp6_connection_count", "ip_address"):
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
