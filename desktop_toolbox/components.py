"""Manage the files owned by the existing model and FFmpeg download tasks."""

import stat
from contextlib import ExitStack

from filelock import FileLock, Timeout

from .disk_allocation import allocated_bytes
from .file_manager import show_in_file_manager
from .task import ModelTask


def _usage(tasks):
    used = 0
    present = False
    for task in tasks:
        for installed, partial, _ in task._cache_entries():
            for path in (installed, partial):
                try:
                    info = path.lstat()
                    if stat.S_ISREG(info.st_mode):
                        used += allocated_bytes(path, info)
                    present = True
                except FileNotFoundError:
                    continue
    return used, present


class Components:
    def __init__(self, api, ffmpeg):
        self._tools = {"translation": api, "speech": api.speech, "synthesis": api.synthesis,
                       "ocr": api.ocr, "removal": api.removal, "ffmpeg": ffmpeg}
        self._media = api.media
        self._web_download = api.web_download
        self._use_locks = {"ocr": api.ocr._engine_lock, "removal": api.removal._edit_lock}

    def _tool(self, key):
        if key not in self._tools:
            raise ValueError("未知的组件。")
        return self._tools[key]

    def _tasks(self, key):
        tool = self._tool(key)
        return list(tool._programs.values()) if key == "ffmpeg" else [tool]

    def _ffmpeg_in_use(self):
        speech = self._tools["speech"]
        return bool((speech._worker and speech._state["ready"]) or self._media._worker
                    or self._media._loading or self._media._processes or self._web_download._worker)

    def status(self):
        items = []
        for key, tool in self._tools.items():
            tasks = self._tasks(key)
            if key == "ffmpeg":
                state = tool.status()
                size = state["size"]
                in_use = self._ffmpeg_in_use()
            else:
                # Speech status also contains the transcript. Only fetch model fields here.
                state = ModelTask.status(tool) if key == "speech" else tool.status()
                size = tool._size
                lock = self._use_locks.get(key)
                in_use = bool((tool._worker and state["ready"]) or (lock and lock.locked()))
            used, present = _usage(tasks)
            platforms = sorted({spec.platform for task in tasks for _, spec in task._files})
            items.append({"id": key, "size": size, "used": used, "present": present,
                          "platforms": platforms,
                          "stage": state["stage"], "ready": state["ready"], "received": state["received"],
                          "error": "" if state["ready"] else state["error"], "inUse": in_use,
                          "missing": state.get("missing", [])})
        return items

    def download(self, key):
        self._tool(key).download()

    def details(self, key):
        directory = self._tool(key)._directory.absolute()
        files = []
        for task in self._tasks(key):
            for _, spec in task._files:
                source = task.archive if key == "ffmpeg" else spec
                files.append({"name": spec.filename, "sourceName": source.filename, "url": source.url,
                              "platform": source.platform})
        return {"directory": str(directory), "files": files}

    def open_location(self, key):
        tool = self._tool(key)
        entries = [entry for task in self._tasks(key) for entry in task._cache_entries()]
        if len(entries) == 1:
            installed, partial, _ = entries[0]
            for path in (installed, partial):
                if path.is_file():
                    show_in_file_manager(path.absolute())
                    return
        tool._directory.mkdir(parents=True, exist_ok=True)
        show_in_file_manager(tool._directory.absolute(), select=False)

    def pause(self, key):
        # A paired device may already have finished downloading and started inference.
        for task in self._tasks(key):
            with task._lock:
                if task._state["stage"] in ("connecting", "downloading"):
                    task.cancel()

    def remove(self, key):
        tasks = self._tasks(key)
        with ExitStack() as locks:
            if key == "ffmpeg":
                locks.enter_context(self._tools["speech"]._lock)
                locks.enter_context(self._media._lock)
                locks.enter_context(self._web_download._lock)
                if self._ffmpeg_in_use():
                    raise ValueError("音视频工具正在使用 FFmpeg。")
            use_lock = self._use_locks.get(key)
            if use_lock:
                if not use_lock.acquire(blocking=False):
                    raise ValueError("工具正在处理图片，请稍后移除。")
                locks.callback(use_lock.release)
            for task in tasks:
                locks.enter_context(task._lock)
                if task._worker:
                    raise ValueError("组件正在使用或下载，请等待任务结束后移除。")

            entries = [entry for task in tasks for entry in task._cache_entries()]
            try:
                for path in dict.fromkeys(lock for _, _, lock in entries):
                    if path.parent.is_dir():
                        locks.enter_context(FileLock(path, timeout=0))
            except Timeout:
                raise ValueError("另一个工具箱窗口正在处理组件，请稍后移除。") from None

            for task in tasks:
                task._unload_model()
                try:
                    for installed, partial, _ in task._cache_entries():
                        partial.unlink(missing_ok=True)
                        installed.unlink(missing_ok=True)
                finally:
                    if not all(path.is_file() for path, _ in task._files) or not task._state["ready"]:
                        task._update(stage="idle", ready=False, received=sum(task._received_sizes()), error="")
