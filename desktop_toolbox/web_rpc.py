"""Browser operations on the same tools used by the desktop bridge."""

import inspect
import logging
import math
import secrets
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

import anyio

from .transfer_http import TransferError, upload_name

MODEL = ("configuration", "status", "download", "cancel")
METHODS = {
    "": (*MODEL, "translate", "get_theme", "set_theme", "get_navigation_mode", "set_navigation_mode",
         "system_snapshot", "terminate_process", "port_snapshot", "file_owners"),
    "hosts": ("snapshot", "search", "verify"),
    "network": ("configuration", "discover", "route", "dns", "dns_profile", "change_dns", "flush_dns", "start", "status", "stop"),
    "awake": ("configuration", "status", "start", "stop"),
    "components": ("status", "details", "download", "pause", "remove"),
    "speech": (*MODEL, "import_link", "download_engine", "pause_download"),
    "synthesis": (*MODEL, "synthesize"),
    "ocr": MODEL,
    "removal": (*MODEL, "current_document", "remove", "undo", "select_person"),
    "media": ("status", "start", "cancel", "remove", "download_engine", "pause_download"),
    "web_download": ("enqueue", "download_engine", "pause_download"),
    "images": ("status", "start", "cancel", "remove", "preview"),
    "transfer": ("status", "networks", "connection_settings", "start", "stop", "remove", "set_uploads",
                 "clear_history", "send_text", "clear_texts", "cancel"),
    "disk_analyzer": ("start", "view", "stop"),
}


class Uploads:
    """One-use file handles. Keep inputs while an asynchronous consumer needs them."""

    def __init__(self):
        self._root = tempfile.TemporaryDirectory(prefix="toolbox-browser-")
        self._lock = threading.Lock()
        self._pending = {}
        self._retained = {}

    async def receive(self, request, name):
        key = secrets.token_urlsafe(20)
        directory = Path(self._root.name) / key
        directory.mkdir()
        path = directory / name
        try:
            async with await anyio.open_file(path, "xb") as dest:
                async for block in request.stream():
                    await dest.write(block)
            with self._lock:
                self._pending[key] = path, time.monotonic()
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        return key

    @contextmanager
    def take(self, keys):
        if not isinstance(keys, list) or not keys or not all(isinstance(k, str) for k in keys):
            raise ValueError("请选择文件。")
        with self._lock:
            if len(set(keys)) != len(keys) or any(k not in self._pending for k in keys):
                raise ValueError("上传文件已失效，请重新选择。")
            paths = [self._pending.pop(k)[0] for k in keys]
        retained = {}
        try:
            yield paths, retained
        finally:
            with self._lock:
                self._retained.update(retained)
            for path in paths:
                if path not in retained:
                    shutil.rmtree(path.parent, ignore_errors=True)

    def collect(self):
        with self._lock:
            stale = [self._pending.pop(k)[0] for k, (_, stamp) in list(self._pending.items())
                     if time.monotonic() - stamp > 3600]
            for path, in_use in list(self._retained.items()):
                if not in_use():
                    stale.append(path)
                    del self._retained[path]
        for path in stale:
            shutil.rmtree(path.parent, ignore_errors=True)

    def close(self):
        self._root.cleanup()


class WebRPC:
    def __init__(self, api, uploads):
        self.api = api
        self.uploads = uploads
        self.methods = {}
        for prefix, names in METHODS.items():
            tool = getattr(api, prefix) if prefix else api
            for name in names:
                self.methods[(prefix + "." if prefix else "") + name] = getattr(tool, name)
        self.methods.update({
            "files.import": self.import_files,
            "files.discard": self.discard,
            "disk_analyzer.start": self.scan,
            "transfer.receive_folder": self.receive_folder,
            "web_download.status": lambda: api.web_download.status(browser=True),
            "web_download.retry": lambda key: api.web_download.retry(key, browser=True),
            "web_download.cancel": lambda key=None: api.web_download.cancel(key, browser=True),
            "web_download.clear_finished": lambda: api.web_download.clear_finished(browser=True),
        })

    def discard(self, files):
        with self.uploads.take(files):
            pass

    def receive_folder(self, name):
        try:
            name = upload_name(quote(name, safe=""))
        except TransferError as exc:
            raise ValueError(str(exc)) from exc
        downloads = (Path.home() / "Downloads").resolve()
        directory = (downloads / name).resolve()
        if directory.parent != downloads:
            raise ValueError("请选择主机下载目录中的子目录。")
        directory.mkdir(parents=True, exist_ok=True)
        self.api.transfer._set_folder(directory)

    def scan(self, source, folder=None):
        if source == "folder":
            if not isinstance(folder, str) or not Path(folder).is_absolute():
                raise ValueError("请输入工具箱主机上的文件夹绝对路径。")
            return self.api.disk_analyzer._start_folder(Path(folder))
        return self.api.disk_analyzer.start(source)

    def import_files(self, tool, files, language="auto", keep_awake=False):
        if tool not in ("speech", "ocr", "removal", "media", "images", "transfer"):
            raise ValueError("工具不支持文件导入。")
        target = getattr(self.api, tool)
        with self.uploads.take(files) as (paths, retained):
            if tool == "images":
                return target._add(paths, uploaded=True)
            if tool == "speech":
                with target._lock:
                    target.import_files(paths, language, keep_awake)
                    retained[paths[0]] = target._worker.is_alive
                return None
            if tool == "media" or tool == "transfer":
                def in_use(path):
                    with target._lock:
                        items = target._items if tool == "media" else target._files
                        return any(item.get("path") and Path(item["path"]) == path for item in items.values())
                try:
                    if tool == "media":
                        return target.import_files(paths, uploaded=True)
                    return target.import_files(paths)
                finally:
                    for path in paths:
                        if in_use(path):
                            retained[path] = lambda p=path: in_use(p)
            return target.import_files(paths)

    def dispatch(self, request):
        if isinstance(request, list) and request:
            replies = [self._call(item) for item in request]
            return [reply for reply in replies if reply is not None] or None
        return self._call(request)

    def _call(self, request):
        def error(code, message):
            return {"jsonrpc": "2.0", "id": identity, "error": {"code": code, "message": message}}

        identity = None
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
            return error(-32600, "无效的 JSON-RPC 请求。")
        identity = request.get("id")
        if (identity is not None and type(identity) not in (str, int, float)
                or isinstance(identity, float) and not math.isfinite(identity)):
            identity = None
            return error(-32600, "无效的请求 ID。")
        params = request.get("params", [])
        method = self.methods.get(request["method"])
        if method is None:
            reply = error(-32601, "找不到该操作。")
        else:
            try:
                if not isinstance(params, (dict, list)):
                    raise TypeError()
                args = params if isinstance(params, list) else []
                kwargs = params if isinstance(params, dict) else {}
                inspect.signature(method).bind(*args, **kwargs)
                result = method(*args, **kwargs)
                reply = {"jsonrpc": "2.0", "id": identity, "result": result}
            except (TypeError, KeyError, IndexError, OverflowError):
                reply = error(-32602, "参数无效或项目已更换，请刷新。")
            except (ValueError, OSError, RuntimeError) as exc:
                reply = error(-32000, str(exc))
            except Exception:
                logging.getLogger(__name__).exception("处理网页操作失败")
                reply = error(-32603, "工具运行失败，请重试。")
        return reply if "id" in request else None
