import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from desktop_toolbox.disk_allocation import allocated_bytes
from desktop_toolbox.disk_analyzer import DiskAnalyzer


class DiskAnalyzerTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.tool = DiskAnalyzer(lambda *_: [self.root])
        self.addCleanup(self.tool._close)

    def finish(self, revision):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            state = self.tool.view(revision)
            if state["stage"] != "scanning":
                return state
            time.sleep(.01)
        self.fail("scan did not finish")

    def test_subtree_ranking_filter_paging_and_stale_selection(self):
        sub = self.root / "合集"
        sub.mkdir()
        for i in range(112):
            (sub / f"{i}.MP4").write_bytes(b"v" * i)
        (self.root / "movie.mp4").write_bytes(b"v" * 900)
        (sub / "model.gguf").write_bytes(b"m" * 400)
        (self.root / "空").mkdir()
        # Give the ranking fixture distinct weights independent of the volume's block size.
        with patch("desktop_toolbox.disk_analyzer.allocated_bytes", side_effect=lambda path, info: info.st_size):
            rev = self.tool.start("folder")
            state = self.finish(rev)
        self.assertEqual(state["bytes"], 1300 + sum(range(112)))
        self.assertEqual(state["files"], 114)
        self.assertEqual(state["folders"], 3)
        folder = state["items"][0]["id"]
        self.assertEqual(state["items"][0]["name"], "合集")
        all_files = self.tool.view(rev, 1, "files", "all")
        self.assertEqual(all_files["items"][0]["name"], "movie.mp4")
        ranking = self.tool.view(rev, folder, "files", "video")
        self.assertEqual((ranking["count"], ranking["items"][0]["name"]), (100, "111.MP4"))
        self.assertEqual(ranking["size"], sum(range(12, 112)))
        last = self.tool.view(rev, folder, "files", "video", 9)
        self.assertEqual((last["page"], len(last["items"]), last["items"][-1]["name"]), (3, 10, "12.MP4"))
        self.assertEqual(self.tool.view(rev, folder, "files", "archive")["count"], 0)
        temp_index = self.tool._temp.name
        new = self.tool.start("again")
        self.finish(new)
        self.assertFalse(Path(temp_index).exists())
        with self.assertRaises(ValueError):
            self.tool.reveal(rev, folder)

    def test_links_do_not_recurse_or_double_count(self):
        original = self.root / "data"
        original.write_bytes(b"abc")
        os.link(original, self.root / "second")
        try:
            (self.root / "loop").symlink_to(self.root, target_is_directory=True)
        except OSError:
            pass  # Windows may require developer mode to create symlinks.
        state = self.finish(self.tool.start("folder"))
        self.assertEqual((state["logical"], state["files"], state["folders"]), (3, 1, 1))
        self.assertEqual(state["bytes"], allocated_bytes(original, original.stat()))
        self.assertEqual(state["skipped"], len(list(self.root.iterdir())) - 1)

    @unittest.skipUnless(hasattr(os.stat_result, "st_blocks"), "requires POSIX allocated block counts")
    def test_sparse_image_counts_only_allocated_blocks_in_tree_and_ranking(self):
        folder = self.root / "images"
        folder.mkdir()
        sparse = folder / "disk.raw"
        with sparse.open("wb") as image:
            image.truncate(64 * 1024**2)
        regular = self.root / "data"
        regular.write_bytes(os.urandom(32768))
        on_disk = sparse.stat().st_blocks * 512
        written = regular.stat().st_blocks * 512
        if on_disk >= written:
            self.skipTest("test volume did not create a sparse file")
        rev = self.tool.start("folder")
        state = self.finish(rev)
        self.assertEqual(state["bytes"], written + on_disk)
        self.assertEqual(state["logical"], sparse.stat().st_size + regular.stat().st_size)
        self.assertEqual(state["bytes"], state["size"])
        self.assertEqual(state["items"], state["tiles"])
        self.assertEqual([i["name"] for i in state["items"]], ["data", "images"])
        directory = state["items"][1]
        self.assertEqual((directory["size"], directory["logical"]), (on_disk, sparse.stat().st_size))
        image = self.tool.view(rev, directory["id"])["items"][0]
        self.assertEqual((image["size"], image["logical"]), (on_disk, sparse.stat().st_size))
        self.assertEqual(self.tool.view(rev, 1, "files")["items"][0]["name"], "data")

    def test_stop_retains_a_consistent_partial_snapshot(self):
        child = self.root / "nested"
        child.mkdir()
        (child / "unvisited").touch()
        entered, proceed = Event(), Event()
        scan = os.scandir

        def wait_at_child(path):
            if Path(path) == child:
                entered.set()
                proceed.wait(5)
            return scan(path)

        with patch("desktop_toolbox.disk_analyzer.os.scandir", side_effect=wait_at_child):
            rev = self.tool.start("folder")
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.tool.view(rev)["stage"], "scanning")
                self.tool.stop()
            finally:
                proceed.set()
            state = self.finish(rev)
        self.assertEqual(state["stage"], "stopped")
        self.assertEqual((state["bytes"], state["files"], state["folders"]), (0, 0, 2))
        self.assertEqual(self.finish(self.tool.start("again"))["files"], 1)
