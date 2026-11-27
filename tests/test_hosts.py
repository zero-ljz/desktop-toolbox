import codecs
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop_toolbox.hosts import HostsTool, _BEGIN, _END
from desktop_toolbox.hosts_write import digest, replace_hosts
from desktop_toolbox.web_rpc import METHODS


class HostsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "hosts"
        self.original = codecs.BOM_UTF8 + b"# \x80 original\r\n127.0.0.1 localhost LOOPBACK # alias\r\n"
        self.path.write_bytes(self.original)
        self.tool = HostsTool(self.root / "history", self.path)
        self.row = dict(ip="192.0.2.1", domain="API.test.", enabled=True, note="测试 ' & $")

    def apply(self, rules):
        view = self.tool.snapshot()
        plan = self.tool.preview(view["version"], rules)
        return self.tool.apply(plan["version"], rules)

    def test_roundtrip_preserves_other_edits_and_supports_restart(self):
        other = b"::1 outside.test # later\r\n"
        plan = self.tool.preview(self.tool.snapshot()["version"], [self.row])
        self.assertIn("+192.0.2.1\tapi.test # 测试 ' & $", plan["lines"])
        self.path.chmod(0o640)
        self.apply([self.row])
        self.assertTrue(self.path.read_bytes().startswith(self.original))
        if os.name != "nt":
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)
        self.assertIn(b"api.test", self.path.read_bytes())
        with self.path.open("ab") as writer:
            writer.write(other)
        self.tool = HostsTool(self.root / "history", self.path)
        self.assertFalse(self.apply(None)["canUndo"])
        self.assertEqual(self.path.read_bytes(), self.original + other)

    def test_no_final_newline_or_empty_file(self):
        for content in (b"127.0.0.1 localhost", b"", codecs.BOM_UTF8):
            self.path.write_bytes(content)
            self.apply([self.row])
            self.apply(None)
            self.assertEqual(self.path.read_bytes(), content)

    def test_stale_preview_and_changed_managed_block(self):
        version = self.tool.snapshot()["version"]
        self.tool.preview(version, [self.row])
        self.path.write_bytes(self.original + b"# edited\n")
        with self.assertRaisesRegex(ValueError, "其他程序"):
            self.tool.apply(version, [self.row])
        self.apply([self.row])
        self.path.write_bytes(self.path.read_bytes().replace(b"api.test", b"edited.test"))
        self.assertFalse(self.tool.snapshot()["canUndo"])
        with self.assertRaisesRegex(ValueError, "可撤销"):
            self.apply(None)

    def test_conflicts_aliases_validation_and_toggle(self):
        bad = dict(self.row, domain="loopback")
        with self.assertRaisesRegex(ValueError, "第 2 行.*127.0.0.1 localhost LOOPBACK"):
            self.apply([bad])
        self.assertEqual(self.tool.search("ALIAS")["rows"][0]["line"], 2)
        with self.assertRaisesRegex(ValueError, "多条"):
            self.apply([self.row, self.row])
        for changes in (dict(ip="1.2.3"), dict(domain="bad\nname"), dict(note="one\ntwo"),
                        dict(domain="127.1"), dict(enabled="no")):
            with self.assertRaises(ValueError):
                self.tool.validate(dict(self.row, **changes))
        self.apply([dict(bad, enabled=False), self.row, dict(self.row, ip="2001:db8::1")])
        disabled = [dict(row, enabled=False) for row in self.tool.snapshot()["rules"]]
        self.apply(disabled)
        self.assertEqual(self.tool.snapshot()["rules"], disabled)
        self.assertEqual(self.path.read_bytes().count(b"# disabled: "), 3)
        self.apply(None)
        self.assertEqual(sum(r["enabled"] for r in self.tool.snapshot()["rules"]), 2)

    def test_malformed_markers_and_unknown_managed_lines(self):
        for lines in ([_END], [_BEGIN, _BEGIN, _END], [_BEGIN, b"# external comment", _END]):
            self.path.write_bytes(b"\n".join(lines))
            with self.assertRaisesRegex(ValueError, "区块"):
                self.apply([self.row])

    def test_failed_write_keeps_backup_and_previous_undo(self):
        self.apply([self.row])
        before = self.path.read_bytes()
        with patch("desktop_toolbox.hosts.replace_hosts", side_effect=ValueError("未授权")):
            with self.assertRaisesRegex(ValueError, "未授权"):
                self.apply([])
        self.assertEqual(self.path.read_bytes(), before)
        self.apply(None)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_writer_rechecks_expected_revision_and_cleans_up(self):
        with self.assertRaisesRegex(ValueError, "其他程序"):
            replace_hosts(self.path, b"changed", digest(b"stale"))
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_resolution_uses_host_and_browser_methods_are_read_only(self):
        self.assertEqual(set(METHODS["hosts"]), {"snapshot", "search", "verify"})
        with patch("desktop_toolbox.network_dns.socket.getaddrinfo",
                   return_value=[(0, 0, 0, "", ("2001:db8::1", 0))]) as resolver:
            result = self.tool.verify("2001:db8:0:0::1", "API.TEST")
        self.assertEqual(resolver.call_args.args[0], "api.test")
        self.assertEqual(result["actual"], ["2001:db8::1"])
        self.assertTrue(result["matches"])
