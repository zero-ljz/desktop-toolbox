"""Batch image conversion for the native and paired browser clients."""

import os
import re
import secrets
import shutil
import threading
import unicodedata
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile, TemporaryDirectory, TemporaryFile
from zipfile import ZipFile

from PIL import Image

from .file_import import clipboard_content
from .image_encoding import FORMATS, encode, open_image, settings
from .transfer import open_verified_file, publish_file
from .transfer_http import TransferError


@dataclass
class Entry:
    path: Path
    stat: os.stat_result
    owned: bool
    info: dict
    output: Path | None = None


def result_name(name, extension, taken):
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(name).stem)
    # Leave room for a suffix, extension and collision number on all target filesystems.
    stem = stem.encode("utf-8")[:210].decode("utf-8", "ignore").strip(". ") or "图片"
    base = stem + "-转换"
    if PureWindowsPath(base).is_reserved():
        base = "_" + base
    number = 1
    while True:
        suffix = "" if number == 1 else f" ({number})"
        name = f"{base}{suffix}.{extension}"
        normalized = unicodedata.normalize("NFC", name).casefold()
        if normalized not in taken:
            taken.add(normalized)
            return name
        number += 1


class ImageConverter:
    def __init__(self, file_dialog):
        self._dialog = file_dialog
        self._temp = TemporaryDirectory(prefix="toolbox-images-")
        self._root = Path(self._temp.name)
        self._lock = threading.RLock()
        self._entries = {}
        self._worker = self._archive = None
        self._cancel = threading.Event()
        self._closed = False
        self._version = 0
        self._notice = ""

    def status(self):
        with self._lock:
            return {"items": [entry.info.copy() for entry in self._entries.values()],
                    "taskId": self._version, "running": self._worker is not None,
                    "stopping": self._cancel.is_set() and self._worker is not None, "notice": self._notice}

    def _idle(self):
        if self._closed or self._worker:
            raise ValueError("请等待当前转换结束。")

    def _check_version(self, task_id):
        if self._version != task_id:
            raise ValueError("图片队列已更换，请刷新后重试。")

    def choose_files(self):
        from webview import FileDialog

        paths = self._dialog(FileDialog.OPEN, allow_multiple=True,
                             file_types=("图片 (*.jpg;*.jpeg;*.png;*.webp)",))
        if paths:
            self.import_files(paths)

    def import_files(self, paths):
        self._add(clipboard_content() if paths is None else paths)

    def _add(self, sources, uploaded=False):
        with self._lock:
            self._idle()
            errors = []
            if isinstance(sources, Image.Image):
                with sources:
                    path = self._root / (secrets.token_hex(12) + ".png")
                    try:
                        sources.save(path, "PNG")
                        self._register(path, "剪贴板图片.png", owned=True)
                    except Exception:
                        path.unlink(missing_ok=True)
                        raise
            elif isinstance(sources, (tuple, list)):
                known = {entry.path for entry in self._entries.values()}
                for raw in sources:
                    path = Path(raw or "")
                    if path in known:
                        continue
                    local = None
                    try:
                        if not path.is_file():
                            raise ValueError("请选择本地图片文件。")
                        if uploaded:
                            local = self._root / secrets.token_hex(12)
                            shutil.move(path, local)
                        self._register(local or path, path.name, owned=uploaded)
                        known.add(path)
                    except (OSError, ValueError, SyntaxError) as exc:
                        if local:
                            local.unlink(missing_ok=True)
                        errors.append(f"{path.name}：{exc}")
            else:
                raise ValueError("请复制图片文件或粘贴截图。")
            self._notice = "\n".join(errors)

    def _register(self, path, name, owned):
        with path.open("rb") as stream, open_image(stream) as image:
            stat = os.fstat(stream.fileno())
            width, height = image.size
            if image.getexif().get(274) in (5, 6, 7, 8):
                width, height = height, width
            key = secrets.token_hex(10)
            info = dict(id=key, name=name, format=image.format, width=width, height=height,
                        bytes=stat.st_size, state="ready", result=None, detail="")
        self._entries[key] = Entry(path, stat, owned, info)
        self._version += 1

    def _forget(self, path):
        if path:
            # An already served file may stay open on Windows. Its private name is
            # never reused, and the session directory is cleaned after the server exits.
            with suppress(PermissionError):
                path.unlink(missing_ok=True)

    def remove(self, key, task_id):
        with self._lock:
            self._idle()
            self._check_version(task_id)
            keys = list(self._entries) if key == "all" else [key]
            for item in keys:
                entry = self._entries.pop(item)
                if entry.owned:
                    self._forget(entry.path)
                self._forget(entry.output)
            self._forget(self._archive)
            self._archive = None
            self._version += 1
            self._notice = ""

    def _encode(self, entry, dest, options, preview=False):
        try:
            stream, _, _ = open_verified_file(entry.path, entry.stat)
        except TransferError as exc:
            raise ValueError("源图片已移动或变更，请重新添加。") from exc
        with stream:
            return encode(stream, dest, options, preview)

    def preview(self, key, options):
        with self._lock, TemporaryFile() as output:
            self._idle()
            return self._encode(self._entries[key], output, settings(options), preview=True)

    def start(self, options, task_id):
        options = settings(options)
        with self._lock:
            self._idle()
            self._check_version(task_id)
            if not self._entries:
                raise ValueError("请先添加图片。")
            self._forget(self._archive)
            self._archive = None
            self._version += 1
            self._cancel.clear()
            for entry in self._entries.values():
                self._forget(entry.output)
                entry.output = None
                entry.info.update(state="queued", detail="", result=None)
            self._worker = threading.Thread(target=self._run, args=(options,), name="image-export", daemon=True)
            self._worker.start()

    def _run(self, options):
        taken = set()
        try:
            for entry in self._entries.values():
                with self._lock:
                    if self._cancel.is_set():
                        break
                    entry.info["state"] = "active"
                path = self._root / secrets.token_hex(12)
                try:
                    with path.open("xb") as dest:
                        result = self._encode(entry, dest, options)
                    with self._lock:
                        if self._cancel.is_set():
                            break
                        result["name"] = result_name(entry.info["name"], FORMATS[options[0]], taken)
                        entry.output = path
                        entry.info.update(state="done", result=result)
                except Exception as exc:
                    with self._lock:
                        entry.info.update(state="failed", detail=str(exc) or "图片转换失败。")
                finally:
                    if entry.output is None:
                        self._forget(path)
        finally:
            with self._lock:
                for entry in self._entries.values():
                    if entry.info["state"] in ("active", "queued"):
                        entry.info["state"] = "cancelled"
                self._worker = None

    def cancel(self, task_id):
        with self._lock:
            self._check_version(task_id)
            self._cancel.set()

    def _completed(self):
        entries = [entry for entry in self._entries.values() if entry.output]
        if not entries:
            raise ValueError("请先转换图片。")
        return entries

    def _output_source(self, key, task_id):
        with self._lock:
            self._check_version(task_id)
            if key == "zip":
                self._idle()
                if self._archive is None:
                    entries = self._completed()
                    path = self._root / secrets.token_hex(12)
                    try:
                        with ZipFile(path, "x") as archive:
                            for entry in entries:
                                archive.write(entry.output, entry.info["result"]["name"])
                    except Exception:
                        path.unlink(missing_ok=True)
                        raise
                    self._archive = path
                return self._archive.open("rb"), "转换图片.zip"
            entry = self._entries.get(key)
            if not entry or not entry.output:
                raise ValueError("图片结果已失效，请重新转换。")
            return entry.output.open("rb"), entry.info["result"]["name"]

    def save(self, key, task_id):
        from webview import FileDialog

        folders = self._dialog(FileDialog.FOLDER)
        if not folders:
            return ""
        folder = Path(folders[0])
        with self._lock:
            self._idle()
            self._check_version(task_id)
            entries = self._completed() if key == "all" else [self._entries[key]]
            saved = 0
            try:
                for entry in entries:
                    with self._output_source(entry.info["id"], task_id)[0] as source:
                        with NamedTemporaryFile(dir=folder, delete_on_close=False) as temp:
                            shutil.copyfileobj(source, temp)
                            temp.close()
                            publish_file(Path(temp.name), entry.info["result"]["name"])
                    saved += 1
            except OSError as exc:
                raise ValueError(f"已保存 {saved} 张到 {folder}，写入失败：{exc}") from exc
            return f"已保存 {saved} 张到 {folder}"

    def _close(self):
        with self._lock:
            self._closed = True
            self._cancel.set()
            worker = self._worker
        if worker:
            worker.join()
        self._temp.cleanup()
