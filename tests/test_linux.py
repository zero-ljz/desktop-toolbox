import io
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop_toolbox.api import ToolboxAPI
from desktop_toolbox.process_env import external_environment
from desktop_toolbox.synthesis import SynthesisTool, _unpack_cli
from desktop_toolbox.model import ModelFile
from desktop_toolbox.synthesis_model import WEIGHTS


@unittest.skipUnless(sys.platform == "linux", "Linux runtime and AppImage launcher")
class LinuxTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_data_directory_follows_xdg_and_rejects_relative_paths(self):
        for configured, expected in ((str(self.root / "custom"), self.root / "custom"),
                                     ("relative", self.root / ".local/share"),
                                     ("", self.root / ".local/share")):
            with self.subTest(xdg=configured), patch.dict(os.environ, {"XDG_DATA_HOME": configured}, clear=True):
                with patch("pathlib.Path.home", return_value=self.root):
                    api = ToolboxAPI()
                try:
                    api.set_theme("dark")
                    self.assertEqual(api._theme_file, expected / "desktop-toolbox/theme.txt")
                    self.assertEqual(api.get_theme(), "dark")
                    self.assertEqual(api.synthesis._directory, expected / "desktop-toolbox/models/qwen3-tts-1.7b-customvoice")
                finally:
                    api._close()

    def test_launcher_handles_spaces_and_preserves_arguments(self):
        appdir = self.root / "Toolbox bundle.AppDir"
        bindir = appdir / "usr/bin"
        bindir.mkdir(parents=True)
        launcher = Path(__file__).resolve().parents[1] / "scripts/linux/AppRun"
        (appdir / "AppRun").write_bytes(launcher.read_bytes())
        program = bindir / "DesktopToolbox"
        program.write_text('#!/bin/sh\nprintf "%s\\n" "$QT_API" "$PYWEBVIEW_GUI" "$@"\n')
        program.chmod(0o755)
        output = subprocess.check_output(["sh", appdir / "AppRun", "a b", "中文"], cwd=self.root, text=True)
        self.assertEqual(output.splitlines(), ["pyside6", "qt", "a b", "中文"])

    def test_linux_speech_engine_extracts_executable_and_shared_libraries(self):
        archive = self.root / "engine.tar.gz"
        with tarfile.open(archive, "w:gz") as bundle:
            for name in ("./audiocpp_cli", "./libggml.so.0", "./model.gguf", "./nested/unwanted"):
                member = tarfile.TarInfo(name)
                member.size = 4
                bundle.addfile(member, io.BytesIO(b"test"))
        directory = self.root / "unpacked"
        directory.mkdir()
        cli = _unpack_cli(archive, directory)
        self.assertTrue(os.access(cli, os.X_OK))
        self.assertEqual(sorted(path.name for path in directory.iterdir()), ["audiocpp_cli", "libggml.so.0"])

    def test_native_children_use_their_own_libraries_in_a_frozen_app(self):
        environment = {"LD_LIBRARY_PATH": "/bundle/_internal", "LD_LIBRARY_PATH_ORIG": "/user/lib",
                       "QT_PLUGIN_PATH": "/bundle/_internal/PySide6/Qt/plugins"}
        with patch.dict(os.environ, environment, clear=True), patch.object(sys, "frozen", True, create=True):
            with patch.object(sys, "_MEIPASS", "/bundle/_internal", create=True):
                engine = external_environment(self.root)
                system = external_environment()
        self.assertEqual(engine["LD_LIBRARY_PATH"], str(self.root) + ":/user/lib")
        self.assertEqual(system["LD_LIBRARY_PATH"], "/user/lib")
        self.assertNotIn("QT_PLUGIN_PATH", system)

    def test_arm64_speech_uses_native_engine_and_only_downloads_weights(self):
        cli = self.root / "audiocpp_cli"
        with patch("desktop_toolbox.synthesis.ENGINE", None), patch.dict(os.environ, {"PATH": str(self.root)}, clear=True):
            missing = SynthesisTool(self.root, None)
            with self.assertRaisesRegex(ValueError, "ARM64"):
                missing.download()
            cli.touch(mode=0o755)
            tool = SynthesisTool(self.root, None)
            self.assertEqual(tool._native_cli, cli)
            self.assertTrue(tool.configuration()["supported"])
            self.assertEqual([spec for _, spec in tool._files], list(WEIGHTS))

    @patch("desktop_toolbox.synthesis.ENGINE", ModelFile("linux-x64.tar.gz", 1, "", ""))
    def test_unsupported_speech_engine_cannot_download_or_run(self):
        with patch("desktop_toolbox.synthesis.os.confstr", return_value="glibc 2.41"):
            tool = SynthesisTool(self.root, None)
        self.assertFalse(tool.configuration()["supported"])
        self.assertEqual(tool.status()["stage"], "unavailable")
        with self.assertRaisesRegex(ValueError, "glibc 2.43"):
            tool.download()
        with self.assertRaisesRegex(ValueError, "glibc 2.43"):
            tool.synthesize("测试", "Vivian", "chinese", "")
        self.assertIsNone(tool._worker)
        self.assertFalse(list(self.root.iterdir()))
        with patch("desktop_toolbox.synthesis.os.confstr", return_value="glibc 2.43"):
            self.assertTrue(SynthesisTool(self.root, None).configuration()["supported"])

    def test_linux_speech_engine_rejects_library_links_outside_destination(self):
        archive = self.root / "bad-engine.tar.gz"
        with tarfile.open(archive, "w:gz") as bundle:
            member = tarfile.TarInfo("./libbad.so")
            member.type = tarfile.SYMTYPE
            member.linkname = "../outside"
            bundle.addfile(member)
        with self.assertRaises(tarfile.FilterError):
            _unpack_cli(archive, self.root / "unpacked")
