import logging
import os
import sys
import time
from pathlib import Path

from . import appearance, file_owners, model, monitor, ports
from .awake import AwakeTool
from .components import Components
from .disk_analyzer import DiskAnalyzer
from .file_downloader import FileDownloader
from .file_import import clipboard_files, single_file
from .hosts import HostsTool
from .images import ImageConverter
from .media import MediaTool
from .media_runtime import FFmpegRuntime
from .network import NetworkTool
from .ocr import ImageTextTool
from .removal import RemovalTool
from .speech import SpeechTool
from .synthesis import SynthesisTool
from .task import ModelTask
from .transfer import TransferTool
from .translation import LANGUAGES, MAX_CHARS, Translator
from .web_download import WebDownloadTool


class ToolboxAPI(ModelTask):
    def __init__(self, model_dir=None, on_theme_change=None, file_dialog=None):
        if model_dir is None:
            if sys.platform == "darwin":
                base = Path.home() / "Library/Application Support"
            elif sys.platform == "win32":
                base = Path(os.environ["LOCALAPPDATA"])
            else:
                base = Path(os.environ.get("XDG_DATA_HOME", ""))
                if not base.is_absolute():
                    base = Path.home() / ".local/share"
            model_dir = base / "desktop-toolbox" / "models"
        directory = model_dir
        super().__init__(directory, model.TRANSLATION)
        engine = FFmpegRuntime(directory.parent / "ffmpeg")
        self.network = NetworkTool()
        self.hosts = HostsTool(directory.parent / "hosts")
        self.awake = AwakeTool()
        self.speech = SpeechTool(directory, file_dialog, engine, self.awake)
        self.synthesis = SynthesisTool(directory / "qwen3-tts-1.7b-customvoice", file_dialog)
        self.media = MediaTool(engine, file_dialog, self.awake)
        self.web_download = WebDownloadTool(directory.parent, engine, file_dialog)
        self.file_downloader = FileDownloader(directory.parent / "file-downloader", file_dialog) if file_dialog else None
        self.images = ImageConverter(file_dialog)
        self.ocr = ImageTextTool(directory / "ocr", file_dialog)
        self.removal = RemovalTool(directory, file_dialog)
        self.disk_analyzer = DiskAnalyzer(file_dialog)
        self.transfer = TransferTool(directory.parent, file_dialog)
        self._file_dialog = file_dialog
        self._theme_file = directory.parent / "theme.txt"
        self._navigation_file = directory.parent / "navigation.txt"
        self._on_theme_change = on_theme_change
        self._translator = Translator()
        self.components = Components(self, engine)

    def _unload_model(self):
        if self._translator.model is not None:
            self._translator.model.close()
            self._translator.model = None

    def configuration(self):
        return {"languages": list(LANGUAGES.items()), "size": self._size, "maxChars": MAX_CHARS}

    def system_snapshot(self, include_processes=False):
        return monitor.snapshot(include_processes)

    def terminate_process(self, pid, created):
        return monitor.terminate_process(pid, created)

    def port_snapshot(self):
        return ports.snapshot()

    def pick_file_for_lookup(self, paste=False):
        if paste:
            return str(single_file(clipboard_files()))
        from webview import FileDialog

        files = self._file_dialog(FileDialog.OPEN)
        return files[0] if files else None

    def file_owners(self, path):
        return file_owners.snapshot(path)

    def get_theme(self):
        return appearance.read_theme(self._theme_file)

    def set_theme(self, theme):
        appearance.save_theme(self._theme_file, theme)
        if self._on_theme_change:
            try:
                self._on_theme_change(theme)
            except Exception:
                logging.getLogger(__name__).exception("更新窗口标题栏主题失败")

    def get_navigation_mode(self):
        return appearance.read_navigation_mode(self._navigation_file)

    def set_navigation_mode(self, mode):
        appearance.save_navigation_mode(self._navigation_file, mode)

    def translate(self, text, source, target):
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARS:
            raise ValueError(f"请输入 1 至 {MAX_CHARS} 个字符。")
        if target not in LANGUAGES or (source != "auto" and source not in LANGUAGES):
            raise ValueError("请选择支持的语言。")
        if source == target:
            raise ValueError("请选择两种不同的语言。")
        def run():
            begin = time.monotonic()
            result = self._translator.run(
                self._directory / model.TRANSLATION.filename, text, source, target, self._cancel, self._update,
            )
            self._update(stage="done", output=result, elapsed=round(time.monotonic() - begin, 1))

        with self._lock:
            if not self._state["ready"]:
                raise ValueError("请先下载并校验翻译模型。")
            return self._start("loading", run, output="", elapsed=0)

    def _close(self):
        self.network._close()
        self.awake._close()
        self.disk_analyzer._close()
        self.media._close()
        self.web_download._close()
        if self.file_downloader:
            self.file_downloader._close()
        self.images._close()
        self.transfer.stop()
        self.cancel()
        self.speech._close()
        self.synthesis.cancel()
        self.ocr.cancel()
        self.removal.cancel()
