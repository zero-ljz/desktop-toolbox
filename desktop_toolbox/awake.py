import math
import threading
import time
from contextlib import contextmanager

from . import power

MAX_MINUTES = int(threading.TIMEOUT_MAX // 60)


class AwakeTool:
    def __init__(self):
        self._lock = threading.RLock()
        self._manual = None
        self._deadline = None
        self._timer = None
        self._display = False
        self._tasks = {}
        self._closed = False

    def configuration(self):
        system, display = power.capabilities()
        return {"system": system, "display": display, "maxMinutes": MAX_MINUTES}

    def status(self):
        with self._lock:
            remaining = None if self._deadline is None else max(0, math.ceil(self._deadline - time.monotonic()))
            return {"manual": self._manual is not None, "remaining": remaining,
                    "display": self._display, "tasks": list(self._tasks.values())}

    def start(self, minutes=60, display=False):
        if minutes is not None and (type(minutes) is not int or not 1 <= minutes <= MAX_MINUTES):
            raise ValueError(f"请输入 1 至 {MAX_MINUTES} 的整数分钟数。")
        if type(display) is not bool:
            raise ValueError("请选择是否保持屏幕常亮。")
        with self._lock:
            if self._closed:
                raise ValueError("工具箱正在退出。")
            release = power.acquire(display, "桌面工具箱 · 手动保持唤醒")
            # Acquire first so a failed replacement preserves the current session.
            self._stop_manual()
            self._manual = release
            self._display = display
            if minutes is not None:
                seconds = minutes * 60
                self._deadline = time.monotonic() + seconds
                self._timer = threading.Timer(seconds, self._expire, args=(release,))
                self._timer.daemon = True
                try:
                    self._timer.start()
                except RuntimeError:
                    self._stop_manual()
                    raise
            return self.status()

    def _expire(self, release):
        with self._lock:
            if self._manual is release:
                self._stop_manual()

    def _stop_manual(self):
        if self._timer is not None:
            self._timer.cancel()
        if self._manual is not None:
            self._manual()
        self._timer = self._manual = self._deadline = None
        self._display = False

    def stop(self):
        with self._lock:
            self._stop_manual()
            return self.status()

    @contextmanager
    def _task(self, label, enabled):
        if type(enabled) is not bool:
            raise ValueError("请选择是否在处理期间保持唤醒。")
        if not enabled:
            yield
            return
        with self._lock:
            if self._closed:
                raise ValueError("工具箱正在退出。")
            release = power.acquire(False, "桌面工具箱 · " + label)
            self._tasks[release] = label
        try:
            yield
        finally:
            with self._lock:
                if self._tasks.pop(release, None) is not None:
                    release()

    def _close(self):
        with self._lock:
            self._closed = True
            self._stop_manual()
            for release in self._tasks:
                release()
            self._tasks.clear()
