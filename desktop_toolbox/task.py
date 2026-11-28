import threading

from . import model


class ModelTask:
    def __init__(self, directory, *specs):
        self._directory = directory
        self._files = [(directory / spec.filename, spec) for spec in specs]
        self._size = sum(spec.size for spec in specs)
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._worker = None
        self._state = {
            "stage": "idle", "ready": False, "received": sum(self._received_sizes()),
            "taskId": 0, "output": "", "error": "", "elapsed": 0, "revision": 0,
        }
        if all(path.is_file() for path, _ in self._files):
            self._start("checking", self._check)

    def _received_sizes(self):
        sizes = []
        for path, spec in self._files:
            if path.is_file() and path.stat().st_size == spec.size:
                sizes.append(spec.size)
            else:
                part = path.with_suffix(path.suffix + ".part")
                try:
                    sizes.append(min(part.stat().st_size, spec.size))
                except FileNotFoundError:
                    sizes.append(0)
        return sizes

    def _cache_entries(self):
        for path, _ in self._files:
            yield path, path.with_name(path.name + ".part"), path.with_name(path.name + ".lock")

    def _unload_model(self):
        """Release any cached inference engine before deleting its backing files."""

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
            self._update(stage=stage, taskId=self._state["taskId"] + 1, error="", **fields)
            self._worker = threading.Thread(target=self._run, args=(work,), daemon=True)
            self._worker.start()
            return self.status()

    def _run(self, work):
        terminal = None
        try:
            terminal = work()
        except model.Cancelled:
            terminal = dict(stage="paused" if not self._state["ready"] else "cancelled", output="")
        except Exception as exc:
            terminal = dict(stage="error", error=str(exc), output="")
        finally:
            with self._lock:
                self._worker = None
                if self._state["stage"] == "stopping":
                    self._update(stage="cancelled", output="")
                elif isinstance(terminal, dict):
                    self._update(**terminal)

    def _check(self):
        checked = 0
        for path, spec in self._files:
            if not model.verified(path, self._cancel, spec):
                self._update(received=checked)
                raise ValueError("现有模型未通过校验，请点击下载模型。")
            checked += spec.size
        return dict(stage="idle", ready=True, received=self._size)

    def download(self):
        with self._lock:
            if self._state["ready"]:
                return self.status()
            return self._start("connecting", self._download)

    def _download(self):
        sizes = self._received_sizes()
        for index, (path, spec) in enumerate(self._files):
            model.check_cancel(self._cancel)
            other_files = sum(sizes) - sizes[index]

            def report(**fields):
                if "received" in fields:
                    fields["received"] += other_files
                self._update(**fields)

            self._update(stage="connecting")
            model.install(path, self._cancel, report, spec)
            sizes[index] = spec.size
        return dict(stage="idle", ready=True, received=self._size)

    def cancel(self, task_id=None):
        with self._lock:
            if task_id is not None and task_id != self._state["taskId"]:
                raise ValueError("任务已更换，请刷新状态。")
            self._cancel.set()
