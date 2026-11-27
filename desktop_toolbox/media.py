import base64
import os
import secrets
import subprocess
import sys
import threading
from contextlib import contextmanager, nullcontext
from functools import partial
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory, TemporaryFile


from .awake import AwakeTool
from .file_import import clipboard_files
from .media_ffmpeg import clip_range, input_args, inspect_media, plan_export
from .process_env import external_environment
from .transfer import open_verified_file, publish_file


class MediaTool:
    def __init__(self, engine, file_dialog, awake=None):
        self._awake = awake or AwakeTool()
        self._dialog = file_dialog
        self._engine = engine
        self._lock = threading.RLock()
        self._items = {}
        self._output_stats = {}
        self._folder = None
        self._notice = ""
        self._worker = None
        self._task_id = 0
        self._processes = set()
        self._loading = self._cancelled = self._closed = False

    def status(self):
        with self._lock:
            return {"items": [item.copy() for item in self._items.values()],
                    "folder": str(self._folder or ""), "notice": self._notice,
                    "loading": self._loading, "running": self._worker is not None, "taskId": self._task_id,
                    "engine": self._engine.status()}

    def download_engine(self):
        self._engine.download()

    def pause_download(self):
        self._engine.cancel()

    def _idle(self):
        if self._worker or self._loading or self._closed:
            raise ValueError("请等待当前操作结束。")

    @contextmanager
    def _process(self, args, stderr, exporting=False, upload=None):
        with self._lock:
            if self._closed or (exporting and self._cancelled):
                raise InterruptedError()
            exe = self._engine.executable(args[0])
            with (Path(upload).open("rb") if upload else nullcontext(subprocess.DEVNULL)) as source:
                proc = subprocess.Popen([exe, *args[1:]], stdin=source, stdout=subprocess.PIPE,
                                        stderr=stderr, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self._processes.add(proc)
        try:
            yield proc
        finally:
            with self._lock:
                if proc.poll() is None:
                    proc.kill()
                self._processes.discard(proc)
            proc.wait()
            proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

    def _capture(self, args, upload=None):
        with self._process(args, subprocess.PIPE, upload=upload) as proc:
            try:
                data, error = proc.communicate(timeout=45)
            except subprocess.TimeoutExpired:
                raise ValueError("读取媒体超时。") from None
            if proc.returncode:
                raise ValueError(error.decode("utf-8", "replace").strip()[-700:] or "无法读取媒体。")
            return data

    def choose_files(self):
        from webview import FileDialog

        paths = self._dialog(FileDialog.OPEN, allow_multiple=True)
        if paths:
            self._add_files(paths)

    def import_files(self, paths, uploaded=False):
        if not self._engine.status()["ready"]:
            raise ValueError("请先下载 FFmpeg。")
        self._add_files(clipboard_files() if paths is None else paths, uploaded=uploaded)

    def _add_files(self, paths, uploaded=False):
        with self._lock:
            self._idle()
            self._loading = True
            self._notice = ""
            known = {Path(item["path"]) for item in self._items.values()}
        errors = []
        try:
            for raw in paths:
                if self._closed:
                    break
                path = Path(raw or "")
                if path in known:
                    continue
                try:
                    if not raw or not path.is_file():
                        raise ValueError("请选择本地文件。")
                    stat = path.stat()
                    if uploaded:
                        info = inspect_media(None, partial(self._capture, upload=path))
                    else:
                        info = inspect_media(path, self._capture)
                    key = secrets.token_hex(8)
                    with self._lock:
                        self._items[key] = dict(info, id=key, name=path.name, path=str(path),
                                                size=stat.st_size, mtime=str(stat.st_mtime_ns), uploaded=uploaded,
                                                state="ready", detail="", progress=0, output="")
                    known.add(path)
                except (OSError, ValueError) as exc:
                    errors.append(f"{path.name}：{exc}")
        finally:
            with self._lock:
                self._notice = "\n".join(errors)
                self._loading = False

    def remove(self, key):
        with self._lock:
            self._idle()
            self._items.pop(key, None)
            self._output_stats.pop(key, None)

    def choose_folder(self):
        from webview import FileDialog

        selected = self._dialog(FileDialog.FOLDER)
        if selected:
            with self._lock:
                self._idle()
                self._folder = Path(selected[0])

    def open_output(self, key):
        with self._lock:
            output = self._items[key]["output"]
        if output:
            if sys.platform == "darwin":
                subprocess.Popen(["open", str(Path(output).parent)])
            elif sys.platform == "linux":
                subprocess.Popen(["xdg-open", str(Path(output).parent)], env=external_environment())
            else:
                os.startfile(Path(output).parent)

    def _output_source(self, key, task_id):
        with self._lock:
            if task_id != self._task_id or key not in self._output_stats:
                raise ValueError("转码结果已更换，请刷新后再下载。")
            return open_verified_file(Path(self._items[key]["output"]), self._output_stats[key])

    def preview(self, key, settings):
        data = self._preview_bytes(key, settings)
        return "data:video/mp4;base64," + base64.b64encode(data).decode("ascii")

    def _preview_bytes(self, key, settings):
        with self._lock:
            self._idle()
            item = self._items[key]
        upload = item["path"] if item["uploaded"] else None
        start, length = clip_range(item, settings)
        args = ["ffmpeg", "-v", "error", "-nostdin", "-ss", str(start),
                *input_args(None if upload else item["path"]), "-t", str(min(8, length))]
        if item["video"]:
            args += ["-map", f"0:{item['video']['index']}", "-vf",
                     "scale=640:360:force_original_aspect_ratio=decrease:force_divisible_by=2",
                     "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
                     "-crf", "26", "-maxrate", "700k", "-bufsize", "1400k"]
        args += ["-map", "0:a:0?", "-c:a", "aac", "-ac", "2", "-b:a", "96k",
                 "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"]
        return self._capture(args, upload=upload)

    def start(self, options, settings):
        with self._lock:
            self._idle()
            if not self._items:
                raise ValueError("请先添加文件。")
            self._cancelled = False
            self._notice = ""
            self._task_id += 1
            self._output_stats.clear()
            for item in self._items.values():
                item.update(state="queued", detail="", output="", progress=0)
            self._worker = threading.Thread(target=self._run, args=(options, settings),
                                            daemon=True, name="media-export")
            self._worker.start()

    def _run(self, options, settings):
        try:
            with self._awake._task("音视频转换", options.get("keepAwake", False)):
                self._run_queue(options, settings)
        except Exception as exc:
            with self._lock:
                self._notice = str(exc)
        finally:
            with self._lock:
                for item in self._items.values():
                    if item["state"] == "queued":
                        item["state"] = "cancelled"
                self._worker = None

    def _run_queue(self, options, settings):
        for key, item in self._items.items():
            with self._lock:
                if self._cancelled:
                    break
                item["state"] = "active"
            try:
                self._export(item, options, settings.get(key, {}))
            except Exception as exc:
                with self._lock:
                    item.update(state="cancelled" if self._cancelled else "failed",
                                detail="" if self._cancelled else str(exc))

    def _export(self, item, options, settings):
        path = Path(item["path"])
        stat = path.stat()
        if str(stat.st_mtime_ns) != item["mtime"] or stat.st_size != item["size"]:
            raise ValueError("源文件已变更，请移除后重新添加。")
        plan = plan_export(item, options, settings)
        folder = self._folder or path.parent
        suffix = {"convert": "转换", "extract": "音轨", "compress": "压缩", "clip": "片段"}[options["mode"]]
        name = f"{path.stem}-{suffix}.{plan.extension}"
        with NamedTemporaryFile(prefix=".toolbox-", suffix="." + plan.extension, dir=folder,
                                delete_on_close=False) as temp, TemporaryDirectory() as workdir:
            temp.close()
            output = Path(temp.name)
            upload = path if item["uploaded"] else None
            commands = list(plan.commands(None if upload else path, output, Path(workdir)))
            for index, args in enumerate(commands):
                stage = f"第 {index + 1}/2 遍 · " if plan.two_pass else ""
                with self._lock:
                    item["detail"] = stage + plan.description
                with TemporaryFile() as errors, self._process(args, errors, exporting=True, upload=upload) as proc:
                    for line in proc.stdout:
                        if line.startswith(b"out_time_us=") and plan.duration > 0:
                            value = line.partition(b"=")[2].strip()
                            if value.lstrip(b"-").isdigit():
                                fraction = max(0, min(1, int(value) / 1_000_000 / plan.duration))
                                with self._lock:
                                    item["progress"] = min(99, int(100 * (index + fraction) / len(commands)))
                    if proc.wait():
                        errors.seek(max(0, errors.tell() - 1000))
                        raise ValueError(errors.read().decode("utf-8", "replace").strip() or "FFmpeg 导出失败。")
            with self._lock:
                if self._cancelled:
                    raise InterruptedError()
                info = output.stat()
                if not info.st_size:
                    raise ValueError("导出内容为空，请检查源文件或截取范围。")
                saved = folder / publish_file(output, name)
                self._output_stats[item["id"]] = info
                item.update(state="done", progress=100, detail=plan.description, output=str(saved))

    def cancel(self, task_id=None):
        with self._lock:
            if task_id is not None and self._task_id != task_id:
                raise ValueError("转换任务已更换，请刷新。")
            self._cancelled = True
            for proc in self._processes:
                if proc.poll() is None:
                    proc.kill()

    def _close(self):
        self._engine.cancel()
        with self._lock:
            self._closed = True
            worker = self._worker
            self.cancel()
        if worker:
            worker.join()
