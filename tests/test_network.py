import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import dns.exception
import dns.resolver

from desktop_toolbox import network, network_discovery, network_dns, network_interfaces


class NetworkTests(unittest.TestCase):
    def test_trace_unix_windows_and_unanswered_hops(self):
        unix = network._trace_hop(" 2  router.local (fe80::1%en0)  1.072 ms  *")
        self.assertEqual(unix, {"hop": 2, "ips": ["fe80::1%en0"], "names": ["router.local"],
                                "probes": ["1.072 ms", "*"], "flags": []})
        win = network._trace_hop("  1    <1 ms    1 ms    2 ms   路由器 [192.0.2.1]")
        self.assertEqual(win["ips"], ["192.0.2.1"])
        self.assertEqual(win["names"], ["路由器"])
        self.assertEqual(win["probes"], ["<1 ms", "1 ms", "2 ms"])
        self.assertEqual(network._trace_hop(" 3   *   *   *  请求超时。")["ips"], [])
        self.assertEqual(network._trace_hop(" 2  host (192.0.2.2)  1.2 ms !H")["flags"], ["!H"])
        self.assertIsNone(network._trace_hop("Tracing route to example.test"))
        with patch.object(network.sys, "platform", "darwin"), patch.object(network, "command_args", tuple_args):
            self.assertIn("-l", network._trace_args("::1"))

    def test_statistics_across_timeouts(self):
        series = network._QualitySeries()
        for v in [None, 2, 4, None, 20, 26]:
            result = series.record(v)
        self.assertEqual(result, {"count": 6, "loss": 33.3, "mean": 13, "jitter": 4})
        self.assertIsNone(network._QualitySeries().record(None)["mean"])

    def test_cancel_during_resolution_and_immediate_retry(self):
        tool = network.NetworkTool()
        release, started = threading.Event(), threading.Event()
        def resolve(target):
            if target == "slow.local":
                started.set()
                release.wait(3)
            return "127.0.0.1"
        try:
            with patch.object(network, "_resolve", resolve), patch.object(tool, "_trace") as trace:
                first = tool.start("trace", "slow.local")
                self.assertTrue(started.wait(1))
                with self.assertRaises(ValueError):
                    tool.start("trace", "::1")
                worker = tool._worker
                tool.stop(first["id"])
                worker.join(1)
                self.assertEqual(tool.status()["stage"], "stopped")
                second = tool.start("trace", "127.0.0.1")
                self.assertGreater(second["id"], first["id"])
                with self.assertRaises(ValueError):
                    tool.stop(first["id"])
                release.set()
                deadline = time.monotonic() + 1
                while tool.status()["stage"] == "running" and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertEqual(tool.status()["stage"], "done")
                trace.assert_called_once_with("127.0.0.1")
        finally:
            release.set()
            tool._close()

    def test_merge_neighbors_and_advertisements(self):
        adapter = {"name": "lan", "up": True, "ips": [{"ip": "192.0.2.10"}],
                   "mac": "aa:aa:aa:aa:aa:aa", "gateways": ["192.0.2.1"]}
        rows = [("192.0.2.1", "b:b:b:b:b:b"), ("192.0.2.20", "0C-0C-0C-0C-0C-0C"),
                ("2001:db8::20", "c:c:c:c:c:c"), ("224.0.0.1", "01:00:5e:00:00:01")]
        info = SimpleNamespace(server="printer.local.", port=80, properties={b"path": b"/Admin Panel"},
                               parsed_addresses=lambda: ["192.0.2.20"])
        with patch.object(network_discovery, "snapshot", return_value={"host": "box", "interfaces": [adapter]}), \
             patch.object(network_discovery, "_neighbors", return_value=rows), \
             patch.object(network_discovery, "_announcements", return_value=[("_http", info)]):
            result = network_discovery.discover("lan")
        host, gateway, printer = result["devices"]
        self.assertEqual(host["roles"], ["本机"])
        self.assertEqual(gateway["sources"], ["路由表", "ARP"])
        self.assertEqual(printer["name"], "printer")
        self.assertEqual(printer["ips"], ["192.0.2.20", "2001:db8::20"])
        self.assertEqual(printer["urls"], ["http://192.0.2.20:80/Admin%20Panel"])

    def test_lookup_distinguishes_dns_failures(self):
        with patch.object(network_dns.dns.resolver, "Resolver") as resolver:
            for exc, message in [(dns.resolver.NXDOMAIN(), "NXDOMAIN"), (dns.resolver.NoAnswer(), "NODATA"),
                                 (dns.exception.Timeout(), "超时")]:
                resolver.return_value.resolve.side_effect = exc
                result = network_dns.lookup("example.test.", "CNAME", "192.0.2.53")
                self.assertEqual([r["source"] for r in result["rows"]], ["默认 DNS", "192.0.2.53"])
                self.assertTrue(all(message in row["error"] for row in result["rows"]))

    def test_route_and_target_validation(self):
        route = network_interfaces.route_for("127.0.0.1")
        self.assertEqual(route["source"], "127.0.0.1")
        self.assertTrue(route["interface"])
        self.assertEqual(network_interfaces.domain_input("测试.example."), "xn--0zwm56d.example.")
        for target in ["-n", "bad name", "https://example.test", "::1%bad%zone"]:
            with self.assertRaises(ValueError):
                network.NetworkTool().start("trace", target)


def tuple_args(*args):
    return args
