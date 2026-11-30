import multiprocessing
import os
import secrets
import signal
import subprocess
import threading
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .appearance import _save_preference
from .file_manager import show_in_file_manager
from .transfer import open_verified_file, publish_file
from .video_link import shared_url, shared_urls
from .web_download_worker import AUDIO_FORMATS, HEIGHTS, VIDEO_FORMATS, download_worker

TERMINAL = ("done", "partial", "failed", "cancelled")


class WebDownloadTool:
    def __init__(self, directory, engine, file_dialog):
        self._engine = engine
        self._dialog = file_dialog
        self._setting = directory / "web-download-folder.txt"
        try:
            saved = Path(self._setting.read_text(encoding="utf-8").strip())
        except (OSError, UnicodeError):
            saved = Path()
        self._folder = saved if saved.is_absolute() else Path.home() / "Downloads" / "桌面工具箱下载"
        self._lock = threading.RLock()
        self._context = multiprocessing.get_context("spawn")
        self._jobs = {}
        self._results = {}
        self._worker = None
        self._cancel = threading.Event()
        self._closed = False

    def download_engine(self):
        self._engine.download()

    def pause_download(self):
        self._engine.cancel()

    def status(self, *, browser=False):
        with self._lock:
            return {
                "folder": str(self._folder), "engine": self._engine.status(),
                "jobs": [
                    {**job["state"], "id": key, "url": job["url"], "options": job["options"].copy(),
                     "files": job["files"].copy()}
                    for key, job in self._jobs.items()
                    if not browser or not job["private"]
                ],
            }

    def choose_folder(self):
        from webview import FileDialog

        with self._lock:
            initial = self._folder if self._folder.is_dir() else self._folder.parent
        selected = self._dialog(FileDialog.FOLDER, directory=str(initial))
        if selected:
            with self._lock:
                folder = Path(selected[0]).resolve()
                _save_preference(self._setting, str(folder))
                self._folder = folder

    def open_folder(self):
        with self._lock:
            folder = self._folder
        folder.mkdir(parents=True, exist_ok=True)
        show_in_file_manager(folder, select=False)

    def _executables(self):
        if self._closed:
            raise ValueError("下载工具已关闭。")
        self._engine.executable("ffprobe")
        return self._engine.executable("ffmpeg")

    def choose_cookie_file(self):
        from webview import FileDialog

        selected = self._dialog(FileDialog.OPEN, file_types=("Cookies (*.txt)", "所有文件 (*.*)"))
        return selected[0] if selected else None

    @staticmethod
    def _read_cookies(cookie_path):
        with Path(cookie_path).open("rb") as handle:
            contents = handle.read(1024 * 1024 + 1)
        if len(contents) > 1024 * 1024:
            raise ValueError("Cookies 文件大小上限为 1 MB。")
        try:
            cookies = contents.decode("utf-8-sig")
        except UnicodeError as exc:
            raise ValueError("请选择 UTF-8 编码的 Netscape Cookies 文件。") from exc
        if not cookies.startswith(("# Netscape HTTP Cookie File", "# HTTP Cookie File")):
            raise ValueError("请选择 Netscape 格式的 Cookies 文件。")
        return cookies

    def enqueue_authenticated(self, text, mode, container, height, playlist, cookie_path):
        self._enqueue(text, mode, container, height, playlist, self._read_cookies(cookie_path))

    def enqueue(self, text, mode, container, height, playlist):
        self._enqueue(text, mode, container, height, playlist, None)

    def _enqueue(self, text, mode, container, height, playlist, cookies):
        urls = shared_urls(text)
        if len(urls) > 50:
            raise ValueError("每次最多添加 50 个不同的链接。")
        if not ((mode == "video" and container in VIDEO_FORMATS)
                or (mode == "audio" and container in AUDIO_FORMATS)):
            raise ValueError("请选择可用的音视频格式。")
        if type(height) is not int or height not in HEIGHTS or type(playlist) is not bool:
            raise ValueError("请选择可用的画质和播放列表选项。")
        options = {"mode": mode, "format": container, "height": height if mode == "video" else 0,
                   "playlist": playlist}
        with self._lock:
            self._executables()
            active = {job["url"] for job in self._jobs.values()
                      if job["state"]["stage"] not in TERMINAL and job["options"] == options
                      and job["folder"] == self._folder and job["cookies"] == cookies}
            for url in urls:
                if url not in active:
                    self._jobs[secrets.token_hex(12)] = {
                        "state": {"stage": "queued"}, "url": url, "options": options.copy(),
                        "folder": self._folder, "files": [], "completed": set(), "cookies": cookies,
                        "private": cookies is not None,
                    }
            if all(url in active for url in urls):
                raise ValueError("这些链接已加入队列。")
            self._start()

    def retry(self, key, *, browser=False):
        self._retry(key, browser=browser)

    def retry_authenticated(self, key, cookie_path):
        self._retry(key, cookies=self._read_cookies(cookie_path))

    def _retry(self, key, *, browser=False, cookies=None):
        with self._lock:
            job = self._jobs[key]
            if browser and job["private"]:
                raise KeyError(key)
            self._executables()
            if job["state"]["stage"] not in ("failed", "partial", "cancelled"):
                raise ValueError("当前任务无法重试。")
            job["url"] = shared_url(job["url"])
            if cookies is not None:
                job.update(cookies=cookies, private=True)
                for output in job["files"]:
                    path, expected, _ = self._results[output["id"]]
                    self._results[output["id"]] = path, expected, True
            job["state"] = {"stage": "queued"}
            self._start()

    def cancel(self, key=None, *, browser=False):
        with self._lock:
            jobs = self._jobs.values() if key is None else [self._jobs[key]]
            for job in jobs:
                if browser and job["private"]:
                    continue
                stage = job["state"]["stage"]
                if stage == "queued":
                    job["state"] = {"stage": "cancelled"}
                elif stage not in TERMINAL:
                    job["state"]["stage"] = "stopping"
                    self._cancel.set()

    def clear_finished(self, *, browser=False):
        with self._lock:
            for key, job in list(self._jobs.items()):
                if browser and job["private"]:
                    continue
                if job["state"]["stage"] in TERMINAL:
                    for output in job["files"]:
                        del self._results[output["id"]]
                    del self._jobs[key]

    def open_output(self, key):
        with self._lock:
            path, _, _ = self._results[key]
        if not path.is_file():
            raise ValueError("主机上的文件已移动或无法读取。")
        show_in_file_manager(path)

    def _output_source(self, key, *, browser=False):
        with self._lock:
            path, expected, private = self._results[key]
            if browser and private:
                raise KeyError(key)
            return open_verified_file(path, expected)

    def _start(self):
        if self._worker is None:
            self._worker = threading.Thread(target=self._run, daemon=True)
            self._worker.start()

    def _run(self):
        while True:
            with self._lock:
                job = next((j for j in self._jobs.values() if j["state"]["stage"] == "queued"), None)
                if job is None or self._closed:
                    self._worker = None
                    return
                self._cancel.clear()
                job["state"]["stage"] = "resolving"
            try:
                error = self._download(job)
            except Exception as exc:
                error = str(exc) or "下载进程意外退出，请重试。"
            with self._lock:
                if self._cancel.is_set():
                    stage, error = "cancelled", ""
                elif error:
                    stage = "partial" if job["files"] else "failed"
                elif not job["files"]:
                    stage, error = "failed", "没有找到可下载的音视频，请检查链接和所选格式。"
                else:
                    stage = "done"
                    job["cookies"] = None
                job["state"].update(stage=stage, error=error, percent=None, speed=None, eta=None)

    def _publish(self, job, directory, event):
        filename = event["file"]
        source = directory / filename
        prefix, separator, name = filename.partition(" - ")
        if not separator or not prefix.isdigit() or source.parent != directory or not source.is_file():
            raise ValueError("无法读取下载结果。")
        folder = job["folder"]
        # Stage next to the target so the existing collision-safe publisher can commit it.
        with NamedTemporaryFile(dir=folder, prefix=".toolbox-download-", delete_on_close=False) as temp:
            temp.close()
            temporary = Path(temp.name)
            source.replace(temporary)
            info = temporary.stat()
            name = publish_file(temporary, name)
        key = secrets.token_hex(12)
        self._results[key] = folder / name, info, job["private"]
        job["files"].append({"id": key, "name": name, "size": info.st_size})
        job["completed"].add(event["entry"])

    def _download(self, job):
        with self._lock:
            if self._cancel.is_set():
                return ""
            executable = self._executables()
        folder = job["folder"]
        folder.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=folder, prefix=".toolbox-download-") as directory:
            return self._listen(job, Path(directory), executable)

    def _listen(self, job, directory, executable):
        receiver, sender = self._context.Pipe(duplex=False)
        abort = self._context.Event()
        process = self._context.Process(
            target=download_worker, daemon=True,
            args=(sender, abort, directory, executable, job["url"], job["options"],
                  job["completed"].copy(), job["cookies"]),
        )
        error = None
        try:
            process.start()
            sender.close()
            while not self._cancel.is_set():
                try:
                    if not receiver.poll(0.1):
                        continue
                    event = receiver.recv()
                except (BrokenPipeError, EOFError):
                    break
                with self._lock:
                    if self._cancel.is_set():
                        break
                    if "file" in event:
                        self._publish(job, directory, event)
                    elif "error" in event:
                        error = event["error"]
                        break
                    else:
                        job["state"].update(event)
        finally:
            abort.set()
            sender.close()
            receiver.close()
            if process.pid is not None:
                process.join(timeout=1)
                if process.is_alive():
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                                       capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
                    else:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    if process.is_alive():
                        process.kill()
                    process.join()
            process.close()
        return error if error is not None else "下载进程意外退出，请重试。"

    def _close(self):
        with self._lock:
            self._closed = True
            self.cancel()
            worker = self._worker
        if worker:
            worker.join()
