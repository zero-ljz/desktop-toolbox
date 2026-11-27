import threading

from . import model


class ModelTask:
    def __init__(self, directory, spec):
        self._spec = spec
        self._path = directory / spec.filename
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._worker = None
        part = self._path.with_name(self._path.name + ".part")
        self._state = {
            "stage": "idle", "ready": False, "received": part.stat().st_size if part.is_file() else 0,
            "output": "", "error": "", "elapsed": 0, "revision": 0,
        }
        if self._path.is_file():
            self._start("checking", self._check)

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
        if not model.verified(self._path, self._cancel, self._spec):
            raise ValueError("现有模型未通过校验，请点击下载模型。")
        self._update(stage="idle", ready=True, received=self._spec.size)

    def download(self):
        if self.status()["ready"]:
            return self.status()
        return self._start("connecting", self._download)

    def _download(self):
        model.install(self._path, self._cancel, self._update, self._spec)
        self._update(stage="idle", ready=True, received=self._spec.size)

    def cancel(self):
        self._cancel.set()
