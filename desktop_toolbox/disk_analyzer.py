"""Incremental, read-only directory scans with a temporary, disk-backed index."""
import os
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import psutil

from .disk_allocation import allocated_bytes
from .process_env import external_environment


EXTENSIONS = {
    "video": "mp4 mkv mov avi webm m4v wmv flv ts m2ts mpg mpeg",
    "archive": "zip 7z rar tar gz bz2 xz zst tgz dmg iso",
    "model": "gguf onnx safetensors pt pth ckpt ggml tflite mlmodel mlpackage",
}
KINDS = {ext: kind for kind, extensions in EXTENSIONS.items() for ext in extensions.split()}
PAGE_SIZE = 30
MAP_ITEMS = 14
FILE_LIMIT = 100


def _kind(name):
    lower = name.lower()
    if lower.startswith(("ggml-", "pytorch_model")) and lower.endswith(".bin"):
        return "model"
    return KINDS.get(os.path.splitext(lower)[1][1:], "other")


def _display(value):
    # Unix permits byte sequences that cannot be passed directly through JSON.
    return os.fsdecode(value).encode("utf-8", "replace").decode("utf-8")


@dataclass(slots=True)
class _Directory:
    id: int
    entries: Iterator[os.DirEntry]
    size: int = 0
    logical: int = 0


class DiskAnalyzer:
    def __init__(self, file_dialog):
        self._dialog = file_dialog
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._db = None
        self._temp = None
        self._root = None
        self._revision = 0
        self._stage = "idle"
        self._closed = False

    def start(self, source):
        if source == "folder":
            from webview import FileDialog

            picked = self._dialog(FileDialog.FOLDER)
            if not picked:
                return None
            root = Path(picked[0])
        elif source == "system":
            root = Path(os.environ.get("SystemRoot", "C:\\")).anchor if os.name == "nt" else "/"
            if sys.platform == "darwin" and Path("/System/Volumes/Data").is_dir():
                root = "/System/Volumes/Data"
            root = Path(root)
        elif source == "downloads":
            root = Path.home() / "Downloads"
        elif source == "again" and self._root:
            root = self._root
        else:
            raise ValueError("请选择扫描位置。")
        return self._start_folder(root)

    def _start_folder(self, root):
        root = root.resolve(strict=True)
        if not root.is_dir():
            raise ValueError("所选位置不是文件夹。")
        try:
            usage = psutil.disk_usage(str(root))
            volume = {"used": usage.used, "total": usage.total}
        except OSError:
            volume = None
        with self._lock:
            if self._closed or self._stage == "scanning":
                raise ValueError("请等待当前扫描结束。")
            temp = TemporaryDirectory(prefix="desktop-toolbox-scan-")
            db = sqlite3.connect(Path(temp.name) / "index.db", check_same_thread=False)
            try:
                db.executescript("""
                    CREATE TABLE item(id INTEGER PRIMARY KEY, parent INTEGER, name BLOB,
                                      kind TEXT, size INTEGER, logical INTEGER, last_id INTEGER);
                    CREATE INDEX children ON item(parent, size DESC, id);
                    CREATE INDEX largest ON item(size DESC, id) WHERE kind != 'folder';
                    CREATE INDEX typed ON item(kind, size DESC, id) WHERE kind != 'folder';
                """)
                db.execute("INSERT INTO item VALUES (1, 0, ?, 'folder', 0, 0, NULL)", (os.fsencode(root.name or root.anchor),))
                db.commit()
            except Exception:
                db.close()
                temp.cleanup()
                raise
            self._dispose()
            self._temp, self._db, self._root = temp, db, root
            self._revision += 1
            self._volume = volume
            self._files = self._skipped = self._bytes = self._logical = 0
            self._folders = 1
            self._error = ""
            self._stage = "scanning"
            self._cancel.clear()
            threading.Thread(
                target=self._scan, args=(root, str(Path(temp.name).resolve())),
                name="disk-analysis", daemon=True,
            ).start()
            return self._revision

    def stop(self, revision=None):
        with self._lock:
            if revision is not None and revision != self._revision:
                raise ValueError("扫描任务已更换，请刷新。")
            self._cancel.set()

    def _scan(self, root, temp_path):
        stack = []
        rows, updates = [], []
        hardlinks = set()
        files = skipped = total = logical = 0
        folders = next_id = 1
        last_flush = time.monotonic()

        def publish():
            # Each frame holds direct files and finished children. Add the open
            # child chain to publish consistent totals while a subtree is in flight.
            subtotal = logical_subtotal = 0
            for frame in reversed(stack):
                subtotal += frame.size
                logical_subtotal += frame.logical
                updates.append((subtotal, logical_subtotal, None, frame.id))
            with self._lock:
                if self._closed:
                    return
                with self._db:
                    self._db.executemany("INSERT INTO item VALUES (?, ?, ?, ?, ?, ?, NULL)", rows)
                    self._db.executemany("UPDATE item SET size=?, logical=?, last_id=? WHERE id=?", updates)
                self._files, self._folders, self._skipped = files, folders, skipped
                self._bytes, self._logical = total, logical
            rows.clear()
            updates.clear()

        stage, error = "done", ""
        try:
            device = root.stat().st_dev
            stack.append(_Directory(1, os.scandir(root)))
            while stack and not self._cancel.is_set():
                if len(rows) >= 2048 or time.monotonic() - last_flush >= 0.25:
                    publish()
                    last_flush = time.monotonic()
                frame = stack[-1]
                try:
                    entry = next(frame.entries, None)
                except OSError:
                    skipped += 1
                    entry = None
                if entry is None:
                    frame.entries.close()
                    stack.pop()
                    updates.append((frame.size, frame.logical, next_id, frame.id))
                    if stack:
                        stack[-1].size += frame.size
                        stack[-1].logical += frame.logical
                    continue
                try:
                    # On Windows DirEntry.stat omits file identity and volume.
                    info = os.lstat(entry.path) if os.name == "nt" else entry.stat(follow_symlinks=False)
                    if (info.st_dev != device or stat.S_ISLNK(info.st_mode)
                            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                        skipped += 1
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        if entry.path == temp_path:
                            continue
                        child = os.scandir(entry.path)
                        next_id += 1
                        folders += 1
                        rows.append((next_id, frame.id, os.fsencode(entry.name), "folder", 0, 0))
                        stack.append(_Directory(next_id, child))
                    elif stat.S_ISREG(info.st_mode):
                        if info.st_nlink > 1:
                            identity = (info.st_dev, info.st_ino)
                            if identity in hardlinks:
                                skipped += 1
                                continue
                        allocated = allocated_bytes(entry.path, info)
                        if info.st_nlink > 1:
                            hardlinks.add(identity)
                        files += 1
                        next_id += 1
                        frame.size += allocated
                        frame.logical += info.st_size
                        total += allocated
                        logical += info.st_size
                        rows.append((next_id, frame.id, os.fsencode(entry.name), _kind(entry.name), allocated, info.st_size))
                    else:
                        skipped += 1
                except OSError:
                    skipped += 1
            publish()
            if self._cancel.is_set():
                stage = "stopped"
        except (OSError, sqlite3.Error) as exc:
            stage, error = "failed", str(exc)
        finally:
            for frame in stack:
                frame.entries.close()
            with self._lock:
                self._stage, self._error = stage, error

    def _trail(self, item):
        chain = []
        while item:
            parent, name = self._db.execute("SELECT parent, name FROM item WHERE id=?", (item,)).fetchone()
            chain.append((item, os.fsdecode(name)))
            item = parent
        return chain[::-1]

    def view(self, revision=0, folder=1, mode="directory", kind="all", page=0):
        with self._lock:
            if not self._db:
                return {"stage": "idle"}
            if revision != self._revision:
                folder, page = 1, 0
            directory = self._db.execute("SELECT size,last_id FROM item WHERE id=? AND kind='folder'", (folder,)).fetchone()
            if directory is None:
                raise ValueError("目录已更新，请返回扫描起点。")
            size, end = directory
            columns = "SELECT id, name, kind, size, logical FROM item "
            order = " ORDER BY size DESC, id"
            if mode == "files":
                # IDs are assigned in depth-first order. A directory and all its
                # descendants occupy one interval, including during a partial scan.
                where = "WHERE kind != 'folder'"
                args = []
                if folder != 1:
                    where += " AND id > ? AND id <= ?"
                    args.extend((folder, end if end is not None else self._files + self._folders))
                if kind != "all":
                    where += " AND kind=?"
                    args.append(kind)
                rows = self._db.execute(columns + where + order + " LIMIT ?", (*args, FILE_LIMIT)).fetchall()
                count, size = len(rows), sum(row[3] for row in rows)
                page = max(0, min(int(page), (count - 1) // PAGE_SIZE))
                tiles, listing = rows[:MAP_ITEMS], rows[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
            else:
                count, = self._db.execute("SELECT count(*) FROM item WHERE parent=?", (folder,)).fetchone()
                page = max(0, min(int(page), (count - 1) // PAGE_SIZE))
                query = columns + "WHERE parent=?" + order + " LIMIT ? OFFSET ?"
                listing = self._db.execute(query, (folder, PAGE_SIZE, page * PAGE_SIZE)).fetchall()
                tiles = self._db.execute(query, (folder, MAP_ITEMS, 0)).fetchall() if page else listing[:MAP_ITEMS]

            def item(row):
                key, name, file_kind, allocated, logical = row
                result = {"id": key, "name": _display(name), "kind": file_kind, "size": allocated, "logical": logical}
                if mode == "files":
                    result["relative"] = _display(os.path.join(*(part for _, part in self._trail(key)[len(trail):])))
                return result

            trail = self._trail(folder)
            return {
                "revision": self._revision, "stage": self._stage, "error": self._error,
                "root": _display(self._root), "files": self._files, "folders": self._folders,
                "skipped": self._skipped, "bytes": self._bytes, "logical": self._logical, "volume": self._volume,
                "size": size, "count": count,
                "trail": [{"id": key, "name": _display(name)} for key, name in trail],
                "tiles": [item(row) for row in tiles], "items": [item(row) for row in listing],
                "page": page, "pages": max(1, (count + PAGE_SIZE - 1) // PAGE_SIZE),
            }

    def reveal(self, revision, item):
        with self._lock:
            if self._db is None or revision != self._revision or not self._db.execute("SELECT 1 FROM item WHERE id=?", (item,)).fetchone():
                raise ValueError("请重新选择要定位的项目。")
            path = self._root.joinpath(*(name for _, name in self._trail(item)[1:]))
        if not path.exists():
            raise ValueError("该项目已移动或删除，请重新扫描。")
        if sys.platform == "darwin":
            subprocess.run(["/usr/bin/open", "-R", str(path)], check=True)
        elif os.name == "nt":
            subprocess.Popen(f'explorer.exe /select,"{path}"', executable=Path(os.environ["SystemRoot"]) / "explorer.exe")
        else:
            subprocess.Popen(["xdg-open", str(path.parent)], env=external_environment())

    def _dispose(self):
        if self._db:
            self._db.close()
            self._db = None
        if self._temp:
            self._temp.cleanup()
            self._temp = None

    def _close(self):
        with self._lock:
            self._closed = True
            self.stop()
            self._dispose()
