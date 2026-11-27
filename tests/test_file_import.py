import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from desktop_toolbox.removal import RemovalTool
from desktop_toolbox.speech import SpeechTool


class FileImportTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_image_drop_and_paste_reset_editor_only_after_success(self):
        path = self.folder / "图片.png"
        Image.new("RGB", (4, 3)).save(path)
        tool = RemovalTool(self.folder, None)
        opened = tool.import_files([str(path)])
        self.assertEqual(opened["name"], path.name)
        with patch("desktop_toolbox.file_import.clipboard_content", return_value=Image.new("RGBA", (6, 5))):
            pasted = tool.import_files(None)
        self.assertEqual(pasted["size"], (6, 5))
        for paths in ([str(path), str(path)], [None], [str(self.folder)]):
            with self.assertRaises(ValueError):
                tool.import_files(paths)
        tool._require_image(pasted["version"])
        self.assertFalse(pasted["canUndo"])

    def test_speech_pastes_one_file_with_selected_language(self):
        path = self.folder / "sample.wav"
        path.touch()
        speech = SpeechTool(self.folder, None, Mock())
        with patch.object(speech, "_begin") as begin:
            with patch("desktop_toolbox.file_import.clipboard_content", return_value=[str(path)]):
                speech.import_files(None, "ja")
            with self.assertRaises(ValueError):
                speech.import_files([str(path), str(path)], "ja")
            begin.assert_called_once_with(path, "ja", False)
