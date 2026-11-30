"""Persist the desktop file download queue and schedule work through aria2."""

import base64
import errno
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import uuid
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from filelock import FileLock, Timeout

from .appearance import _save_preference
from .aria2_runtime import Aria2Error, Aria2Process, Aria2Runtime
from .file_import import clipboard_files
from .file_manager import show_in_file_manager


MAX_QUEUE = 500
MAX_BATCH = 50
MAX_TORRENT = 4 * 1024 * 1024
SNAPSHOT_KEYS = ["status", "totalLength", "completedLength", "downloadSpeed", "followedBy",
                 "bittorrent", "errorCode", "errorMessage"]
FINISHED = ("done", "failed")
INFO_HASH = re.compile(r"urn:btih:(?:[0-9a-f]{40}|[a-z2-7]{32})", re.IGNORECASE | re.ASCII)


def link_entries(text):
    if not isinstance(text, str) or len(text) > 65536:
        raise ValueError("链接内容过长，请分批添加。")
    links = list(dict.fromkeys(line.strip() for line in text.splitlines() if line.strip()))
    if not links or len(links) > MAX_BATCH:
        raise ValueError(f"请输入 1 至 {MAX_BATCH} 条链接，每行一条。")
    entries = []
    for index, link in enumerate(links, 1):
        try:
            url = urlsplit(link)
            if any(char.isspace() or ord(char) < 32 for char in link) or len(link) > 8192:
                raise ValueError
            if url.scheme in ("http", "https") and url.hostname:
                url.port  # Validate an explicitly supplied port.
                name = unquote(url.path.rsplit("/", 1)[-1]) or url.hostname
                entries.append(("http", link, name))
            elif url.scheme == "magnet":
                query = parse_qs(url.query)
                if not any(INFO_HASH.fullmatch(value) for value in query.get("xt", ())):
                    raise ValueError
                entries.append(("magnet", link, query.get("dn", ["磁力链接"])[0]))
            else:
                raise ValueError
        except ValueError:
            raise ValueError(f"第 {index} 行不是有效的 HTTP(S) 或 BitTorrent 磁力链接。") from None
    return entries


class FileDownloader:
    def __init__(self, directory, file_dialog):
        self._directory = Path(directory)
        self._dialog = file_dialog
        self._queue_file = self._directory / "queue.json"
        self._owner = FileLock(str(self._directory / "queue.lock"), thread_local=False)
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._closed = False
        self._thread = None
        self._process = None
        self._gids = {}
        self._jobs = {}
        self._folder = str((Path.home() / "Downloads").resolve())
        self._concurrency = 3
        self._speed = 0
        self._error = ""
        self._dirty = False
        self._runtime = Aria2Runtime(self._directory / "engine")
        if self._queue_file.is_file():
            with self._lock:
                try:
                    self._connect()
                    self._wake_worker()
                except ValueError as exc:
                    self._error = str(exc)

    def _connect(self):
        if self._closed:
            raise ValueError("文件下载器已关闭。")
        if self._owner.is_locked:
            return
        try:
            self._directory.mkdir(parents=True, exist_ok=True)
            self._owner.acquire(timeout=0)
        except Timeout:
            raise ValueError("另一个桌面工具箱窗口正在使用文件下载器。") from None
        except OSError as exc:
            raise ValueError(f"无法打开下载队列目录（{exc}）。") from exc
        try:
            if self._queue_file.is_file():
                data = json.loads(self._queue_file.read_text(encoding="utf-8"))
                self._folder = data["folder"]
                self._concurrency = data["concurrency"]
                self._speed = data["speed"]
                self._jobs = {job["id"]: job for job in data["jobs"]}
                for job in self._jobs.values():
                    if job["stage"] == "downloading":
                        job["stage"] = "queued"
                    job["speed"] = 0
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self._owner.release()
            raise ValueError("无法读取下载队列，请检查文件 " + str(self._queue_file)) from exc
        self._error = ""

    def _save(self):
        self._dirty = True
        _save_preference(self._queue_file, json.dumps({
            "folder": self._folder, "concurrency": self._concurrency, "speed": self._speed,
            "jobs": list(self._jobs.values()),
        }, ensure_ascii=False))
        self._dirty = False

    def status(self):
        with self._lock:
            if not self._owner.is_locked and self._queue_file.is_file():
                try:
                    self._connect()
                    self._wake_worker()
                except ValueError as exc:
                    self._error = str(exc)
            return {"engine": self._runtime.status(), "folder": self._folder, "error": self._error,
                    "concurrency": self._concurrency, "speed": self._speed,
                    "jobs": [dict(job) for job in self._jobs.values() if job["stage"] != "removing"]}

    def refresh_engine(self):
        with self._lock:
            self._connect()
            self._runtime.refresh()
            self._wake_worker()

    def install_engine(self):
        with self._lock:
            self._connect()
            installer = self._runtime.installer
            if not installer:
                raise ValueError("请先在系统中安装 aria2。")
            installer.download()
            self._wake_worker()

    def choose_folder(self):
        from webview import FileDialog

        with self._lock:
            self._connect()
            current = Path(self._folder)
        selected = self._dialog(FileDialog.FOLDER, directory=str(current if current.is_dir() else current.parent))
        if selected:
            with self._lock:
                self._connect()
                self._folder = str(Path(selected[0]).resolve())
                self._save()

    def open_folder(self):
        with self._lock:
            folder = Path(self._folder)
        folder.mkdir(parents=True, exist_ok=True)
        show_in_file_manager(folder, select=False)

    def set_limits(self, concurrency, speed):
        if type(concurrency) is not int or not 1 <= concurrency <= 16:
            raise ValueError("同时下载数必须为 1 至 16。")
        if type(speed) is not int or not 0 <= speed <= 1048576:
            raise ValueError("总限速必须为 0 至 1048576 KiB/s。")
        with self._lock:
            self._connect()
            if self._process:
                self._process.call("changeGlobalOption", {"max-overall-download-limit": str(speed * 1024),
                                                          "max-concurrent-downloads": str(concurrency)})
            self._concurrency, self._speed = concurrency, speed
            self._save()
            self._wake_worker()

    def enqueue(self, text):
        self._add(link_entries(text))

    def choose_torrents(self):
        from webview import FileDialog

        paths = self._dialog(FileDialog.OPEN, allow_multiple=True, file_types=("BT 种子 (*.torrent)",))
        if paths:
            self.import_torrents(list(paths))

    def import_torrents(self, paths):
        if paths is None:
            paths = clipboard_files()
        if not isinstance(paths, list) or not 1 <= len(paths) <= MAX_BATCH:
            raise ValueError(f"请选择 1 至 {MAX_BATCH} 个种子文件。")
        entries = []
        for filename in paths:
            if not isinstance(filename, str):
                raise ValueError("请选择 .torrent 文件。")
            path = Path(filename)
            if path.suffix.lower() != ".torrent" or not path.is_file():
                raise ValueError("请选择 .torrent 文件。")
            with path.open("rb") as source:
                raw = source.read(MAX_TORRENT + 1)
            if not raw or len(raw) > MAX_TORRENT:
                raise ValueError(f"种子文件为空或超过 4 MiB（{path.name}）。")
            entries.append(("torrent", raw, path.name))
        self._add(entries)

    def _input(self, key):
        return self._directory / "inputs" / (key + ".torrent")

    def _add(self, entries):
        with self._lock:
            self._connect()
            existing = {(job["kind"], job["source"]) for job in self._jobs.values()
                        if job["stage"] != "done"}
            jobs = []
            for kind, source, name in entries:
                reference = hashlib.sha256(source).hexdigest() if kind == "torrent" else source
                if (kind, reference) in existing:
                    continue
                existing.add((kind, reference))
                key = uuid.uuid4().hex
                jobs.append((source, dict(id=key, kind=kind, source=reference, name=name,
                                          folder=self._folder, stage="queued", total=0, received=0,
                                          speed=0, error="")))
            if not jobs:
                raise ValueError("这些下载已在队列中。")
            if len(self._jobs) + len(jobs) > MAX_QUEUE:
                raise ValueError("下载队列已满，请先清除部分任务。")
            for source, job in jobs:
                if job["kind"] == "torrent":
                    path = self._input(job["id"])
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(source)
            self._jobs.update((job["id"], job) for _, job in jobs)
            self._save()
            self._wake_worker()

    def _job(self, key):
        job = self._jobs.get(key)
        if not job or job["stage"] == "removing":
            raise ValueError("下载任务已移除，请刷新队列。")
        return job

    def pause(self, key=None):
        self._change_stage(key, ("queued", "downloading"), "paused")

    def resume(self, key=None):
        self._change_stage(key, ("paused",), "queued")

    def retry(self, key):
        self._change_stage(key, ("failed",), "queued")

    def remove(self, key):
        self._change_stage(key, ("queued", "downloading", "paused", *FINISHED), "removing")

    def clear_completed(self):
        self._change_stage(None, ("done",), "removing")

    def _change_stage(self, key, previous, new):
        with self._lock:
            self._connect()
            jobs = [self._job(key)] if key is not None else self._jobs.values()
            for job in jobs:
                if job["stage"] in previous:
                    job.update(stage=new, error="", speed=0)
            self._save()
            self._wake_worker()

    def locate(self, key):
        with self._lock:
            job = self._job(key)
            if job["stage"] != "done":
                raise ValueError("请等待下载完成。")
            path = Path(job["output"])
        if not path.exists():
            raise ValueError("文件已移动或删除。")
        show_in_file_manager(path)

    def _wake_worker(self):
        if not self._thread:
            self._thread = threading.Thread(target=self._run, name="file-downloader", daemon=True)
            self._thread.start()
        self._wake.set()

    def _run(self):
        try:
            while True:
                with self._lock:
                    if self._closed:
                        return
                    try:
                        self._tick()
                    except (Aria2Error, OSError) as exc:
                        self._error = str(exc)
                        self._disconnect()
                    else:
                        self._error = ""
                    interval = (2 if self._error else 0.6) if any(
                        job["stage"] not in FINISHED for job in self._jobs.values()) or self._gids else None
                self._wake.wait(interval)
                self._wake.clear()
        except Exception:
            logging.getLogger(__name__).exception("文件下载器后台任务异常")
            with self._lock:
                self._error = "下载队列处理失败，请重新检测下载引擎。"
        finally:
            with self._lock:
                self._disconnect()
                if not self._closed:
                    self._thread = None

    def _disconnect(self):
        if self._process:
            self._process.close()
            self._process = None
        self._gids.clear()
        for job in self._jobs.values():
            if job["stage"] == "downloading":
                job.update(stage="queued", speed=0)

    def _tick(self):
        if self._dirty:
            self._save()
        if self._gids:
            self._update_downloads()
        for job in list(self._jobs.values()):
            key = job["id"]
            if job["stage"] == "removing" and key not in self._gids:
                try:
                    self._discard_workspace(job)
                    self._input(key).unlink(missing_ok=True)
                except OSError as exc:
                    self._fail(job, exc)
                else:
                    del self._jobs[key]
                    self._save()
            elif job["stage"] in ("publishing", "queued") and job.get("payload"):
                self._finish(job)
        pending = [job for job in self._jobs.values() if job["stage"] == "queued" and not job.get("payload")]
        limit = self._concurrency - sum(job["stage"] == "downloading" for job in self._jobs.values())
        if pending and limit > 0:
            if not self._process:
                executable = self._runtime.executable()
                if executable is None:
                    return
                self._process = Aria2Process(executable, self._directory, self._concurrency, self._speed * 1024)
            for job in pending[:limit]:
                self._start(job)

    def _start(self, job):
        key = job["id"]
        try:
            if key in self._gids:
                self._process.call("unpause", self._gids[key])
            else:
                work = self._workspace(job)
                try:
                    work.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    raise ValueError(f"无法创建下载临时目录（{exc}）。") from exc
                options = {"dir": str(work)}
                if job["kind"] != "http" and "BitTorrent" not in self._process.features:
                    raise ValueError("当前 aria2 程序未启用 BitTorrent 支持。")
                if job["kind"] == "torrent":
                    encoded = base64.b64encode(self._input(key).read_bytes()).decode("ascii")
                    gid = self._process.call("addTorrent", encoded, [], options)
                else:
                    gid = self._process.call("addUri", [job["source"]], options)
                self._gids[key] = gid
        except (ValueError, FileNotFoundError, PermissionError) as exc:
            self._fail(job, exc)
        else:
            job.update(stage="downloading", speed=0, error="")
            self._save()

    def _update_downloads(self):
        downloads = list(self._gids.items())
        snapshots = self._process.snapshots([gid for _, gid in downloads], SNAPSHOT_KEYS)
        for (key, gid), status in zip(downloads, snapshots, strict=True):
            job = self._jobs[key]
            if status is None:
                del self._gids[key]
                if job["stage"] == "downloading":
                    job.update(stage="queued", speed=0)
                continue
            state = status["status"]
            children = status.get("followedBy", [])
            if state == "complete" and children:
                self._gids[key] = children[0]
                self._forget(gid)
                continue
            if job["stage"] == "queued" and state in ("active", "waiting"):
                job["stage"] = "downloading"
                self._save()
            if state != "removed":
                job.update(total=int(status["totalLength"]), received=int(status["completedLength"]),
                           speed=int(status["downloadSpeed"]) if job["stage"] == "downloading" else 0)
            if job["stage"] == "removing" and state in ("active", "waiting", "paused"):
                self._interrupt("forceRemove", gid)
                continue
            if state in ("complete", "error", "removed"):
                del self._gids[key]
                try:
                    if job["stage"] == "removing":
                        continue
                    if state == "complete":
                        self._prepare_output(job, gid)
                    else:
                        self._fail(job, status.get("errorMessage") or "下载中断，请重试。")
                finally:
                    self._forget(gid)
                continue
            if job["stage"] == "paused" and state in ("active", "waiting"):
                self._interrupt("forcePause", gid)
            name = (status.get("bittorrent") or {}).get("info", {}).get("name")
            if name:
                job["name"] = name

    def _interrupt(self, method, gid):
        try:
            self._process.call(method, gid)
        except Aria2Error:
            pass  # The task may have finished since the last snapshot.

    def _forget(self, gid):
        self._interrupt("removeDownloadResult", gid)

    def _fail(self, job, error):
        job.update(stage="failed", speed=0, error=str(error))
        self._save()

    def _workspace(self, job):
        folder = Path(job["folder"])
        root = folder / ".toolbox-downloads"
        work = root / job["id"]
        if work.resolve() != work or root.is_symlink():
            raise PermissionError("下载的临时目录指向了其他位置。")
        return work

    def _discard_workspace(self, job):
        work = self._workspace(job)
        if work.exists():
            shutil.rmtree(work)
        try:
            work.parent.rmdir()
        except OSError:
            pass  # Other queued files may still use this directory.

    def _prepare_output(self, job, gid):
        try:
            work = self._workspace(job)
            files = self._process.call("getFiles", gid)
            parts = {Path(file["path"]).resolve().relative_to(work).parts[0] for file in files}
            if len(parts) != 1:
                raise ValueError("下载内容的文件结构无法保存。")
            job.update(stage="publishing", payload=parts.pop(), speed=0)
            self._save()
        except (ValueError, IndexError) as exc:
            self._fail(job, exc)

    def _finish(self, job):
        try:
            source = self._workspace(job) / job["payload"]
            folder = Path(job["folder"])
            target = Path(job["output"]) if job.get("output") else None
            if source.exists():
                number = 0
                while target is None or (os.path.lexists(target) and not (target.exists() and source.samefile(target))):
                    name = source.name if number == 0 else f"{source.stem} ({number}){source.suffix}"
                    number += 1
                    target = folder / name
                job["output"] = str(target)
                self._save()
                if not os.path.lexists(target):
                    self._move_output(source, target)
            if target is None or not target.exists():
                raise FileNotFoundError("找不到下载完成的文件，请重试。")
            job.update(stage="done", name=target.name, received=job["total"], error="")
            self._save()
            try:
                self._discard_workspace(job)
                self._input(job["id"]).unlink(missing_ok=True)
            except OSError:
                pass  # The completed files are already in the selected folder.
        except FileExistsError:
            pass  # Recalculate the destination on the next pass.
        except (OSError, ValueError) as exc:
            if isinstance(exc, FileNotFoundError):
                job.pop("payload", None)
                job.pop("output", None)
            self._fail(job, exc)

    @staticmethod
    def _move_output(source, target):
        if os.name == "nt" or source.is_dir():
            source.rename(target)
            return
        try:
            os.link(source, target)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.ENOTSUP, errno.ENOSYS):
                raise
            with target.open("xb"):
                pass
            try:
                source.replace(target)
            except OSError:
                target.unlink()
                raise

    def _close(self):
        with self._lock:
            self._closed = True
            if self._runtime.installer:
                self._runtime.installer.cancel()
            self._wake.set()
            thread = self._thread
        if thread:
            thread.join()
        self._owner.release()
