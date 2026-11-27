import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

from PIL import Image

from desktop_toolbox.images import ImageConverter


class ImageConverterTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dialog = Mock(return_value=[str(self.folder)])
        self.tool = ImageConverter(self.dialog)
        self.addCleanup(self.tool._close)

    def make(self, name, size=(80, 40), **kwargs):
        path = self.folder / name
        Image.new("RGBA", size, (120, 20, 60, 32)).save(path, **kwargs)
        return path

    def start(self, fmt="JPEG", edge=32):
        options = dict(format=fmt, quality=88, edge=edge)
        self.tool.start(options, self.tool.status()["taskId"])

    def completed(self):
        deadline = time.monotonic() + 5
        while self.tool.status()["running"] and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(self.tool.status()["running"])
        return self.tool.status()

    def test_preview_matches_export_after_rotation_and_alpha_compositing(self):
        exif = Image.Exif()
        exif[274], exif[315] = 6, "private"
        source = self.make("肖像.png", exif=exif)
        self.dialog.return_value = [str(source)]
        self.tool.choose_files()
        file, = self.tool.status()["items"]
        self.assertEqual((file["width"], file["height"]), (40, 80))
        opts = dict(format="JPEG", quality=88, edge=32)
        preview = self.tool.preview(file["id"], opts)
        self.assertTrue(preview["after"].startswith("data:image/png;base64,"))
        self.assertEqual((preview["width"], preview["height"]), (16, 32))
        self.start()
        state = self.completed()
        with self.tool._output_source(file["id"], state["taskId"])[0] as stream:
            with Image.open(stream) as image:
                self.assertEqual(image.size, (16, 32))
                self.assertFalse(image.getexif())
                self.assertGreater(min(image.getpixel((8, 8))), 220)
        self.assertEqual(state["items"][0]["result"]["bytes"], preview["bytes"])

    def test_png_webp_keep_alpha_and_tiny_images_stay_small(self):
        with patch("desktop_toolbox.images.clipboard_content", return_value=Image.new("RGBA", (10, 4), (123, 42, 16, 64))):
            self.tool.import_files(None)
        file, = self.tool.status()["items"]
        for fmt in ["PNG", "WEBP"]:
            with self.subTest(fmt=fmt):
                self.start(fmt, 1920)
                state = self.completed()
                with self.tool._output_source(file["id"], state["taskId"])[0] as stream, Image.open(stream) as image:
                    self.assertEqual((image.format, image.size), (fmt, (10, 4)))
                    self.assertEqual(image.getpixel((2, 1))[3], 64)
        self.tool.remove("all", state["taskId"])
        self.assertFalse(list(self.tool._root.iterdir()))

    def test_duplicates_animation_bad_input_and_native_export(self):
        first, second = self.make("素材.png"), self.make("素材.webp")
        animated = self.make("动图.png", save_all=True, append_images=[Image.new("RGBA", (80, 40))], duration=100)
        bad = self.folder / "bad.jpg"
        bad.write_text("broken")
        self.tool.import_files([first, bad, first, second, animated])
        state = self.tool.status()
        self.assertEqual(len(state["items"]), 2)
        self.assertIn("动图", state["notice"])
        self.assertIn("bad.jpg", state["notice"])
        for edge in [-1, 1.1, "120", 32769]:
            with self.assertRaises(ValueError):
                self.tool.start(dict(format="PNG", edge=edge, quality=80), state["taskId"])
        self.start("PNG", 0)
        state = self.completed()
        with self.tool._output_source("zip", state["taskId"])[0] as stream, ZipFile(stream) as archive:
            self.assertEqual(archive.namelist(), ["素材-转换.png", "素材-转换 (2).png"])
        old = self.folder / "素材-转换.png"
        old.write_bytes(b"keep")
        self.assertIn("已保存 2 张", self.tool.save("all", state["taskId"]))
        self.assertEqual(old.read_bytes(), b"keep")
        self.assertTrue((self.folder / "素材-转换 (1).png").exists())
        self.assertTrue((self.folder / "素材-转换 (2).png").exists())
        self.tool.remove(state["items"][0]["id"], state["taskId"])
        with self.assertRaises(ValueError):
            self.tool._output_source("zip", state["taskId"])
        with self.tool._output_source("zip", self.tool.status()["taskId"])[0] as stream, ZipFile(stream) as archive:
            self.assertEqual(archive.namelist(), ["素材-转换 (2).png"])
        self.assertTrue(first.exists())

    def test_png_recompression_preserves_palette_transparency_and_grayscale_depth(self):
        palette = Image.new("P", (3, 2))
        palette.putpalette([255, 0, 0, 0, 0, 255])
        palette.save(self.folder / "索引.png", transparency=0)
        Image.new("I;16", (3, 2), 32001).save(self.folder / "灰度.png")
        self.tool.import_files([self.folder / "索引.png", self.folder / "灰度.png"])
        self.start("PNG", 0)
        state = self.completed()
        first, second = state["items"]
        with self.tool._output_source(first["id"], state["taskId"])[0] as stream, Image.open(stream) as image:
            self.assertEqual((image.mode, image.info["transparency"]), ("P", 0))
        with self.tool._output_source(second["id"], state["taskId"])[0] as stream, Image.open(stream) as image:
            self.assertEqual(image.getpixel((1, 1)), 32001)

    def test_changed_source_fails_individually_and_later_item_succeeds(self):
        first, second = self.make("改动.png"), self.make("正常.png", size=(1, 4000))
        self.tool.import_files([first, second])
        first.unlink()
        self.make("改动.png", size=(6, 4))
        self.start(edge=16)
        state = self.completed()
        self.assertEqual([i["state"] for i in state["items"]], ["failed", "done"])
        self.assertIn("变更", state["items"][0]["detail"])
        info = self.tool.preview(state["items"][1]["id"], dict(format="PNG", edge=16, quality=80))
        self.assertEqual((info["width"], info["height"]), (1, 16))

    def test_cancel_keeps_completed_results_and_drops_partial_files(self):
        self.tool.import_files([self.make(name + ".png") for name in ["一", "二", "三"]])
        entered, release = threading.Event(), threading.Event()
        real_encode = self.tool._encode

        def slow(entry, *args):
            if entry.info["name"] == "二.png":
                entered.set()
                release.wait(4)
            return real_encode(entry, *args)

        with patch.object(self.tool, "_encode", slow):
            self.start()
            try:
                self.assertTrue(entered.wait(3))
                version = self.tool.status()["taskId"]
                with self.assertRaises(ValueError):
                    self.tool.remove("all", version)
                self.tool.cancel(version)
            finally:
                release.set()
            state = self.completed()
        self.assertEqual([i["state"] for i in state["items"]], ["done", "cancelled", "cancelled"])
        self.assertEqual(len(list(self.tool._root.iterdir())), 1)
        self.start("WEBP")
        self.assertTrue(all(i["state"] == "done" for i in self.completed()["items"]))
