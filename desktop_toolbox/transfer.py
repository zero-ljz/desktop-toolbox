import os
import secrets
import socket
import stat
import threading
import time
from collections import deque
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

import segno
from PIL import Image

from .file_import import clipboard_content
from .transfer_http import MAX_TEXT_BYTES, ShareServer, TransferError, disconnect


def network_addresses():
    addresses = []
    # Ask the routing table for its preferred interface without transmitting data.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            addresses.append(probe.getsockname()[0])
    except OSError:
        pass
    try:
        addresses.extend(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    return list(dict.fromkeys(ip for ip in addresses if not ip.startswith("127.") and ip != "0.0.0.0"))


class TransferTool:
    def __init__(self, settings_dir, file_dialog):
        self._dialog = file_dialog
        self._folder_setting = settings_dir / "transfer-folder.txt"
        try:
            saved = Path(self._folder_setting.read_text(encoding="utf-8").strip())
        except (OSError, UnicodeError):
            saved = Path()
        self._folder = saved if saved.is_absolute() else Path.home() / "Downloads" / "桌面工具箱接收"
        self._lock = threading.RLock()
        self._lifecycle = threading.Lock()
        self._server = None
        self._qr = ""
        self._uploads = True
        self._files = {}
        self._jobs = {}
        self._received_files = {}
        self._connections = {}
        self._drop_notice = ""
        self._texts = deque(maxlen=20)
        self._text_version = 0

    def networks(self):
        return network_addresses()

    def status(self, text_version=None):
        with self._lock:
            return {
                "url": self._server.url if self._server else "", "qr": self._qr,
                "folder": str(self._folder), "dropNotice": self._drop_notice,
                **self._manifest(text_version, host=True),
                "jobs": [job.copy() for job in reversed(self._jobs.values())],
            }

    def start(self, address):
        with self._lifecycle, self._lock:
            if self._server:
                return
            if address not in network_addresses():
                raise ValueError("该网络地址已不可用，请刷新地址并重新选择。")
            try:
                server = ShareServer(address, self)
            except OSError as exc:
                raise ValueError("无法在所选网络开启共享，请刷新地址后重试。") from exc
            try:
                self._qr = segno.make_qr(server.url, error="m").png_data_uri(scale=4)
                threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1},
                                 name="lan-transfer", daemon=True).start()
                self._server = server
            except Exception:
                server.server_close()
                self._qr = ""
                raise

    def stop(self):
        with self._lifecycle:
            with self._lock:
                server, self._server = self._server, None
                self._qr = ""
                self._texts.clear()
                self._text_version += 1
                for key in list(self._connections):
                    self.cancel(key)
            if server:
                server.shutdown()
                server.close_connections()
                server.server_close()

    def choose_files(self):
        from webview import FileDialog

        paths = self._dialog(FileDialog.OPEN, allow_multiple=True)
        if paths:
            self._add_files(paths)

    def _add_files(self, paths):
        skipped = 0
        with self._lock:
            known = {item.get("path") for item in self._files.values()}
            for raw in paths:
                if not raw:
                    skipped += 1
                    continue
                path = Path(raw)
                try:
                    info = path.stat()
                except OSError:
                    skipped += 1
                    continue
                if not stat.S_ISREG(info.st_mode):
                    skipped += 1
                    continue
                if path not in known:
                    key = secrets.token_urlsafe(12)
                    self._files[key] = {"path": path, "stat": info, "name": path.name, "size": info.st_size}
                    known.add(path)
            self._drop_notice = f"已跳过 {skipped} 个文件夹或无法读取的项目。" if skipped else ""

    def import_files(self, paths):
        source = clipboard_content() if paths is None else paths
        if isinstance(source, Image.Image):
            with source, BytesIO() as buffer:
                source.save(buffer, "PNG")
                data = buffer.getvalue()
            with self._lock:
                key = secrets.token_urlsafe(12)
                self._files[key] = {"data": data, "name": "剪贴板图片.png", "size": len(data)}
                self._drop_notice = ""
        elif isinstance(source, (list, tuple)) and source:
            self._add_files(source)
        else:
            raise ValueError("请先复制文件或截图。")

    def remove(self, key):
        with self._lock:
            self._files.pop(key, None)

    def set_uploads(self, enabled):
        with self._lock:
            self._uploads = bool(enabled)

    def choose_folder(self):
        from webview import FileDialog

        selected = self._dialog(FileDialog.FOLDER)
        if selected:
            self._set_folder(Path(selected[0]))

    def _set_folder(self, folder):
        with self._lock:
            self._folder_setting.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=self._folder_setting.parent, mode="w", encoding="utf-8",
                                    delete_on_close=False) as temp:
                temp.write(str(folder))
                temp.close()
                Path(temp.name).replace(self._folder_setting)
            self._folder = folder

    def open_folder(self):
        with self._lock:
            folder = self._folder
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)

    def cancel(self, key):
        with self._lock:
            conn = self._connections.pop(key, None)
            if conn:
                self._jobs[key]["state"] = "cancelled"
                disconnect(conn)

    def clear_history(self):
        with self._lock:
            self._received_files.clear()
            self._jobs = {key: job for key, job in self._jobs.items() if key in self._connections}

    def _check_text_session(self, url):
        if not self._server or self._server.url != url:
            raise ValueError("共享已关闭或已更换，请查看当前共享状态。")

    def send_text(self, text, url):
        with self._lock:
            self._check_text_session(url)
            self._append_text(text, "send")

    def clear_texts(self, url, through_id):
        with self._lock:
            self._check_text_session(url)
            while self._texts and self._texts[0]["id"] <= through_id:
                self._texts.popleft()
            self._text_version += 1

    def _receive_text(self, server, text, peer):
        with self._lock:
            if self._server is not server:
                raise TransferError(410, "共享已关闭。")
            if not self._uploads:
                raise TransferError(403, "电脑已关闭接收。")
            try:
                self._append_text(text, "receive", peer)
            except ValueError as exc:
                raise TransferError(400, str(exc)) from exc

    def _append_text(self, text, direction, peer=""):
        if not isinstance(text, str) or not text.strip():
            raise ValueError("请输入要发送的文本。")
        if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
            raise ValueError("每条文本最多 64 KiB，请分段发送。")
        self._text_version += 1
        self._texts.append({"id": self._text_version, "text": text, "direction": direction,
                            "peer": peer, "time": int(time.time())})

    def _manifest(self, text_version=None, *, host=False):
        with self._lock:
            version = str(self._text_version)
            texts = None if text_version == version else [
                item.copy() for item in reversed(self._texts) if host or item["direction"] == "send"]
            return {"uploads": self._uploads, "textVersion": version, "texts": texts, "files": [
                {"id": key, "name": item["name"], "size": item["size"]}
                for key, item in self._files.items()
            ]}

    def _source(self, key, *, received=False):
        with self._lock:
            item = (self._received_files if received else self._files).get(key)
            if not item:
                raise TransferError(404, "文件已撤下，请刷新列表。")
            if "data" in item:
                return BytesIO(item["data"]), item["name"], item["size"]
            return open_verified_file(item["path"], item["stat"])

    def _begin(self, server, direction, name, size, connection, peer):
        with self._lock:
            if self._server is not server:
                raise TransferError(410, "共享已关闭。")
            if direction == "receive" and not self._uploads:
                raise TransferError(403, "电脑已关闭文件接收。")
            key = secrets.token_urlsafe(12)
            self._jobs[key] = {"id": key, "direction": direction, "name": name, "size": size,
                               "bytes": 0, "state": "active", "peer": peer, "error": ""}
            self._connections[key] = connection
            completed = [k for k in self._jobs if k not in self._connections]
            for old in completed[:-99]:
                del self._jobs[old]
                self._received_files.pop(old, None)
            return key, self._folder

    def _progress(self, key, count):
        with self._lock:
            if key not in self._connections:
                raise TransferError(409, "传输已取消。")
            self._jobs[key]["bytes"] = count

    def _finish(self, key, *, temp=None, error=""):
        with self._lock:
            if key not in self._connections:
                raise TransferError(409, "传输已取消。")
            job = self._jobs[key]
            if temp is not None:
                info = temp.stat()
                job["name"] = publish_file(temp, job["name"])
                self._received_files[key] = {"path": temp.with_name(job["name"]), "stat": info}
            job.update(state="failed" if error else "done", error=error)
            del self._connections[key]
            return job["name"]


def open_verified_file(path, expected):
    try:
        source = path.open("rb")
        actual = os.fstat(source.fileno())
    except OSError as exc:
        raise TransferError(410, "主机上的文件已移动或无法读取。") from exc
    if (not os.path.samestat(expected, actual) or actual.st_size != expected.st_size
            or actual.st_mtime_ns != expected.st_mtime_ns):
        source.close()
        raise TransferError(409, "主机上的文件已变更，请刷新后重新导出或共享。")
    return source, path.name, actual.st_size


def publish_file(temp, name):
    # Windows rename fails atomically when the destination already exists.
    target = temp.with_name(name)
    number = 1
    while True:
        try:
            if os.name == "nt":
                temp.rename(target)
            else:
                os.link(temp, target)
            return target.name
        except FileExistsError:
            target = temp.with_name(f"{Path(name).stem} ({number}){Path(name).suffix}")
            number += 1
