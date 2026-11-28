import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from filelock import FileLock

from desktop_toolbox.api import ToolboxAPI
from desktop_toolbox.disk_allocation import allocated_bytes
from desktop_toolbox.synthesis_model import ENGINE, WEIGHTS


class ComponentTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.api = ToolboxAPI(root / "models")
        self.addCleanup(self.api._close)
        self.components = self.api.components

    def test_removal_counts_partial_and_installed_files_and_respects_install_lock(self):
        task = self.api.ocr
        entries = list(task._cache_entries())
        installed, _, _ = entries[0]
        _, partial, lock = entries[-1]
        installed.parent.mkdir(parents=True)
        unrelated = installed.parent / "notes.txt"
        for path in (installed, partial, unrelated):
            path.write_bytes(b"x" * 8192)
        used = sum(allocated_bytes(path, path.stat()) for path in (installed, partial))
        row = next(item for item in self.components.status() if item["id"] == "ocr")
        self.assertEqual(row["used"], used)
        with FileLock(lock), self.assertRaises(ValueError):
            self.components.remove("ocr")
        self.assertTrue(installed.exists() and partial.exists())
        with task._engine_lock, self.assertRaises(ValueError):
            self.components.remove("ocr")
        task._engine = object()
        self.components.remove("ocr")
        self.assertIsNone(task._engine)
        self.assertTrue(unrelated.is_file())
        self.assertFalse(installed.exists() or partial.exists())
        self.assertEqual(task.status()["received"], 0)

    def test_stale_pause_and_remove_cannot_interrupt_translation(self):
        installed, _, _ = next(self.api._cache_entries())
        installed.parent.mkdir(parents=True)
        installed.write_bytes(b"model")
        loaded = self.api._translator.model = Mock()
        done = threading.Event()
        self.api._start("translating", done.wait, ready=True)
        worker = self.api._worker
        try:
            self.components.pause("translation")
            self.assertFalse(self.api._cancel.is_set())
            with self.assertRaises(ValueError):
                self.components.remove("translation")
            self.assertTrue(installed.is_file())
        finally:
            done.set()
            worker.join()
        self.components.remove("translation")
        loaded.close.assert_called_once()
        self.assertFalse(self.api.status()["ready"])

    def test_file_details_and_location_match_the_download_manifest(self):
        synthesis = self.components.details("synthesis")
        self.assertIn("speech_tokenizer/model.safetensors", [f["name"] for f in synthesis["files"]])
        for program, file in zip(self.api.media._engine._programs.values(), self.components.details("ffmpeg")["files"], strict=True):
            self.assertEqual((file["name"], file["sourceName"], file["url"]),
                             (program.path.name, program.archive.filename, program.archive.url))
        installed, partial, _ = next(self.api._cache_entries())
        with patch("desktop_toolbox.components.show_in_file_manager") as show:
            self.components.open_location("translation")
            show.assert_called_with(installed.parent, select=False)
            partial.touch()
            self.components.open_location("translation")
            show.assert_called_with(partial)
            partial.replace(installed)
            self.components.open_location("translation")
            show.assert_called_with(installed)

    def test_platforms_distinguish_portable_files_from_native_programs(self):
        rows = {item["id"]: item for item in self.components.status()}
        for key in ("translation", "speech", "ocr", "removal"):
            self.assertEqual(rows[key]["platforms"], ["any"])
            self.assertEqual({f["platform"] for f in self.components.details(key)["files"]}, {"any"})
        synthesis = {f["name"]: f["platform"] for f in self.components.details("synthesis")["files"]}
        self.assertEqual({synthesis[spec.filename] for spec in WEIGHTS}, {"any"})
        if ENGINE:
            self.assertNotEqual(synthesis[ENGINE.filename], "any")
            self.assertEqual(synthesis[ENGINE.filename], ENGINE.platform)
        self.assertEqual(rows["synthesis"]["platforms"], sorted(set(synthesis.values())))
        target = self.api.media._engine._directory.name
        programs = self.components.details("ffmpeg")["files"]
        if programs:
            self.assertEqual({f["platform"] for f in programs}, {target})
            self.assertEqual(rows["ffmpeg"]["platforms"], [target])
        else:
            self.assertEqual(rows["ffmpeg"]["platforms"], [])

    def test_shared_ffmpeg_is_reset_on_both_tools_after_usage_ends(self):
        engine = self.api.media._engine
        for program in engine._programs.values():
            path, partial, _ = next(program._cache_entries())
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"program")
            partial.write_bytes(b"archive")
            program._update(ready=True, received=program.archive.size)
        self.assertTrue(self.api.speech.status()["engine"]["ready"])
        self.api.media._loading = True
        with self.assertRaises(ValueError):
            self.components.remove("ffmpeg")
        self.api.media._loading = False
        self.components.remove("ffmpeg")
        self.assertFalse(self.api.speech.status()["engine"]["ready"])
        self.assertFalse(self.api.media.status()["engine"]["ready"])
        row, = [item for item in self.components.status() if item["id"] == "ffmpeg"]
        self.assertFalse(row["present"])
        self.assertEqual((row["received"], row["used"]), (0, 0))
