import unittest
from dataclasses import replace
from unittest.mock import patch

from desktop_toolbox import dns_settings as dns


class DnsSettingsTests(unittest.TestCase):
    def setUp(self):
        self.original = dns.Profile("key", "lan", "Service", ("192.0.2.2", "192.0.2.1"), False, True)
        self.current = self.original
        self.manager = dns.DnsSettings()
        self.read = self.enterContext(patch.object(dns, "_read", side_effect=lambda _: self.current))
        self.write = self.enterContext(patch.object(dns, "_write", side_effect=self.save))

    def save(self, profile):
        self.current = profile

    def change(self, action, *servers):
        return self.manager.change("lan", self.current.version, action, servers)

    def test_undo_auto_restores_order_and_independent_modes(self):
        changed = self.change("auto")
        self.assertTrue(changed["canUndo"])
        self.assertEqual(changed["servers"], [])
        self.change("auto")  # A repeated no-op must retain undo history.
        restored = self.change("undo")
        self.assertEqual(self.current, self.original)
        self.assertFalse(restored["canUndo"])

    def test_failed_second_write_restores_previous_undo(self):
        self.change("auto")
        automatic = self.current
        def partly_apply(profile):
            self.current = profile
            if profile.servers:
                raise OSError("reapply failed")
        self.write.side_effect = partly_apply
        with self.assertRaisesRegex(OSError, "reapply failed"):
            self.change("manual", "192.0.2.20")
        self.assertEqual(self.current, automatic)
        self.assertTrue(self.manager.get("lan")["canUndo"])
        self.write.side_effect = self.save
        self.change("undo")
        self.assertEqual(self.current, self.original)

    def test_external_change_and_invalid_addresses_do_not_write(self):
        version = self.current.version
        self.current = replace(self.current, key="different active profile")
        with self.assertRaisesRegex(ValueError, "已变化"):
            self.manager.change("lan", version, "auto", [])
        for servers in ([], ["0.0.0.0"], ["224.0.0.1"], ["::1;cmd"]):
            with self.assertRaises(ValueError):
                self.change("manual", *servers)
        self.write.assert_not_called()

    def test_family_order_and_mixed_networkmanager_source(self):
        with patch.object(dns.sys, "platform", "linux"):
            self.current = replace(self.current, auto4=True)
            before = self.current
            result = self.change("manual", "2001:db8::2", "192.0.2.1", "2001:db8::1", "192.0.2.3")
            self.assertEqual(result["servers"], ["192.0.2.1", "192.0.2.3", "2001:db8::2", "2001:db8::1"])
            self.change("undo")
            self.assertEqual(self.current, before)


class PlatformProfileTests(unittest.TestCase):
    def test_mac_uses_the_service_of_the_selected_device(self):
        services = "(1) Wired\n(Hardware Port: Ethernet, Device: en0)\n(2) Home Wi-Fi\n(Hardware Port: Wi-Fi, Device: en1)"
        with patch.object(dns, "_binary", return_value="/usr/sbin/networksetup"), \
             patch.object(dns, "_run", side_effect=[services, "There aren't any DNS Servers set on Home Wi-Fi.\n"]) as run:
            result = dns._mac_profile("en1")
        self.assertEqual(result.key, "Home Wi-Fi")
        self.assertTrue(result.auto4 and result.auto6)
        self.assertEqual(run.call_args.args[0][-2:], ["-getdnsservers", "Home Wi-Fi"])

    def test_nm_undo_preserves_additional_automatic_servers(self):
        key = "9281da43-1149-4db2-8a77-deeff954a6a3"
        with patch.object(dns, "_binary", return_value="/usr/bin/nmcli"), \
             patch.object(dns, "_run", side_effect=[key, "192.0.2.1,192.0.2.2\nno\n\nyes\n"]):
            profile = dns._nm_profile("eth0")
        self.assertEqual((profile.auto4, profile.auto6), (True, False))
        with patch.object(dns.sys, "platform", "linux"), patch.object(dns, "_binary", return_value="nmcli"), \
             patch.object(dns, "_linux_action") as invoke:
            dns._write(profile)
        self.assertEqual(invoke.call_args_list[0].args[0],
                         ["nmcli", "connection", "modify", "uuid", key, "ipv4.dns", "192.0.2.1,192.0.2.2",
                          "ipv4.ignore-auto-dns", "no", "ipv6.dns", "", "ipv6.ignore-auto-dns", "yes"])
        self.assertEqual(invoke.call_args.args[0], ["nmcli", "device", "reapply", "eth0"])

    def test_windows_reset_only_the_automatic_family(self):
        record = {"guid": "{9281da43-1149-4db2-8a77-deeff954a6a3}", "name": "Wi-Fi", "v4": "", "v6": "2001:db8::53"}
        with patch.object(dns, "ps_json", return_value=[record]), patch.object(dns.sys, "platform", "win32"), \
             patch.object(dns, "_windows_admin") as admin:
            profile = dns._windows_profile("Wi-Fi")
            dns._write(profile)
        self.assertEqual((profile.auto4, profile.auto6), (True, False))
        script = admin.call_args.args[0]
        self.assertIn("IPv4 | Set-DnsClientServerAddress -ResetServerAddresses", script)
        self.assertIn("IPv6 | Set-DnsClientServerAddress -ServerAddresses @('2001:db8::53')", script)
