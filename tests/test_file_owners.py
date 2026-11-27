import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from desktop_toolbox import file_owners, windows_file_owners


class FileOwnerTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.directory / "正在使用 file.txt"
        self.path.touch()

    def test_live_owner_and_release(self):
        code = ("import sys\nwith open(sys.argv[1], 'rb'):\n"
                " print('ready', flush=True)\n sys.stdin.readline()")
        with subprocess.Popen([sys.executable, "-c", code, str(self.path)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
            try:
                self.assertEqual(child.stdout.readline().strip(), b"ready")
                rows = file_owners.snapshot(str(self.path))
                self.assertEqual(len([r for r in rows if r["pid"] == child.pid and r["name"]]), 1)
            finally:
                child.communicate(b"close\n", timeout=10)
        self.assertNotIn(child.pid, [r["pid"] for r in file_owners.snapshot(str(self.path))])

    def test_invalid_paths(self):
        for path in [str(self.directory), str(self.directory / "missing"), "relative", "", None]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                file_owners.snapshot(path)

    @unittest.skipIf(sys.platform == "win32", "POSIX filesystem identity")
    def test_linux_fd_alias_and_mapping(self):
        proc = self.directory / "proc"
        fd = proc / "fd"
        fd.mkdir(parents=True)
        (fd / "1").symlink_to(self.path)
        target = self.path.stat()
        device = f"{os.major(target.st_dev):02x}:{os.minor(target.st_dev):02x}".encode()
        inode = str(target.st_ino).encode()
        self.assertTrue(file_owners._linux_uses_file(proc, target, device, inode))
        (fd / "1").unlink()
        (proc / "maps").write_bytes(b"1000-2000 r--p 00000000 " + device + b" " + inode + b"   /alias\n")
        self.assertTrue(file_owners._linux_uses_file(proc, target, device, inode))
        (proc / "maps").write_bytes(b"1000-2000 r--p 00000000 00:00 0\n")
        self.assertFalse(file_owners._linux_uses_file(proc, target, device, inode))

    def test_restart_manager_handles_changing_count_and_closes_session(self):
        rm = Mock()
        rm.RmStartSession.return_value = rm.RmRegisterResources.return_value = 0

        def get_list(session, needed, count, entries, reasons):
            if count._obj.value < 2:
                needed._obj.value = count._obj.value + 1
                return 234
            entries[0].process.pid = 42
            entries[0].app_name = "示例"
            count._obj.value = 1
            return 0

        rm.RmGetList.side_effect = get_list
        with patch.object(windows_file_owners.ctypes, "WinDLL", return_value=rm, create=True):
            self.assertEqual(windows_file_owners.restart_manager_owners(str(self.path)), {42: "示例"})
            rm.RmEndSession.assert_called_once()
            rm.RmRegisterResources.side_effect = OSError("registration failed")
            with self.assertRaises(OSError):
                windows_file_owners.restart_manager_owners(str(self.path))
            self.assertEqual(rm.RmEndSession.call_count, 2)
