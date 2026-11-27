import logging
import os
import threading
import time
from pathlib import Path

from . import appearance, model
from .translation import LANGUAGES, MAX_CHARS, Translator


class ToolboxAPI:
    def __init__(self, model_dir=None, on_theme_change=None):
        directory = model_dir or Path(os.environ["LOCALAPPDATA"]) / "desktop-toolbox" / "models"
        self._path = directory / model.FILENAME
        self._theme_file = directory.parent / "theme.txt"
        self._on_theme_change = on_theme_change
        self._translator = Translator()
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._worker = None
        part = self._path.with_suffix(".gguf.part")
        self._state = {
            "stage": "idle", "ready": False, "received": part.stat().st_size if part.is_file() else 0,
            "output": "", "error": "", "elapsed": 0, "revision": 0,
        }
        if self._path.is_file():
            self._start("checking", self._check)

    def configuration(self):
        return {"languages": list(LANGUAGES.items()), "size": model.SIZE, "maxChars": MAX_CHARS}

    def get_theme(self):
        return appearance.read_theme(self._theme_file)

    def set_theme(self, theme):
        appearance.save_theme(self._theme_file, theme)
        if self._on_theme_change:
            try:
                self._on_theme_change(theme)
            except Exception:
                logging.getLogger(__name__).exception("更新窗口标题栏主题失败")

    def status(self):
        with self._lock:
            return self._state.copy()

    def _update(self, **fields):
        with self._lock:
            self._state.update(fields)
            self._state["revision"] += 1

    def _start(self, stage, work, **fields):
        with self._lock:
            if self._worker and self._worker.is_alive():
                raise ValueError("已有任务正在运行。")
            self._cancel.clear()
            self._update(stage=stage, error="", **fields)
            self._worker = threading.Thread(target=self._run, args=(work,), daemon=True)
            self._worker.start()
            return self.status()

    def _run(self, work):
        try:
            work()
        except model.Cancelled:
            self._update(stage="paused" if not self.status()["ready"] else "cancelled", output="")
        except Exception as exc:
            self._update(stage="error", error=str(exc), output="")
        finally:
            with self._lock:
                self._worker = None

    def _check(self):
        if not model.verified(self._path, self._cancel):
            raise ValueError("现有模型未通过校验，请点击下载模型。")
        self._update(stage="idle", ready=True, received=model.SIZE)

    def download(self):
        if self.status()["ready"]:
            return self.status()
        return self._start("connecting", self._download)

    def _download(self):
        model.install(self._path, self._cancel, self._update)
        self._update(stage="idle", ready=True, received=model.SIZE)

    def translate(self, text, source, target):
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARS:
            raise ValueError(f"请输入 1 至 {MAX_CHARS} 个字符。")
        if target not in LANGUAGES or (source != "auto" and source not in LANGUAGES):
            raise ValueError("请选择支持的语言。")
        if source == target:
            raise ValueError("请选择两种不同的语言。")
        if not self.status()["ready"]:
            raise ValueError("请先下载并校验翻译模型。")

        def run():
            begin = time.monotonic()
            result = self._translator.run(
                self._path, text, source, target, self._cancel, self._update,
            )
            self._update(stage="done", output=result, elapsed=round(time.monotonic() - begin, 1))

        return self._start("loading", run, output="", elapsed=0)

    def cancel(self):
        self._cancel.set()

    def _close(self):
        self.cancel()
