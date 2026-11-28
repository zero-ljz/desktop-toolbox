import multiprocessing
import os
import signal
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory


from . import model
from .awake import AwakeTool
from .file_import import clipboard_files, single_file
from .task import ModelTask
from .transcription import speech_worker
from .video_link import shared_url

LANGUAGES = {
    "auto": "自动识别", "zh": "中文", "en": "英语", "ja": "日语", "ko": "韩语",
    "fr": "法语", "de": "德语", "es": "西班牙语", "pt": "葡萄牙语", "it": "意大利语",
    "ru": "俄语", "ar": "阿拉伯语", "hi": "印地语", "vi": "越南语", "th": "泰语",
}
MEDIA_FILTER = "音视频文件 (*.wav;*.mp3;*.m4a;*.aac;*.flac;*.ogg;*.opus;*.wma;*.mp4;*.mov;*.mkv;*.webm)"


def srt_time(milliseconds):
    seconds, ms = divmod(milliseconds, 1000)
    minutes, sec = divmod(seconds, 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours:02}:{minute:02}:{sec:02},{ms:03}"


class SpeechTool(ModelTask):
    def __init__(self, directory, file_dialog, engine, awake=None):
        self._awake = awake or AwakeTool()
        self._dialog = file_dialog
        self._engine = engine
        self._segments = []
        self._session = 0
        self._context = multiprocessing.get_context("spawn")
        self._finish = None
        super().__init__(directory, model.WHISPER)

    def configuration(self):
        return {"languages": list(LANGUAGES.items()), "size": self._size}

    def download_engine(self):
        self._engine.download("ffmpeg")

    def pause_download(self):
        self._engine.cancel("ffmpeg")

    def status(self, session=None, offset=0):
        with self._lock:
            if session != self._session or not isinstance(offset, int) or not 0 <= offset <= len(self._segments):
                offset = 0
            return {**self._state, "session": self._session, "offset": offset,
                    "segments": self._segments[offset:], "engine": self._engine.status("ffmpeg")}

    def open_file(self, language, keep_awake=False):
        from webview import FileDialog

        files = self._dialog(FileDialog.OPEN, file_types=(MEDIA_FILTER, "所有文件 (*.*)"))
        if files:
            self.import_files(files, language, keep_awake)

    def import_files(self, paths, language, keep_awake=False):
        path = single_file(clipboard_files() if paths is None else paths)
        self._begin(path, language, keep_awake)

    def record(self, language, keep_awake=False):
        self._begin(None, language, keep_awake)

    def import_link(self, text, language, keep_awake=False):
        self._begin(None, language, keep_awake, url=shared_url(text))

    def _begin(self, path, language, keep_awake, url=None):
        with self._lock:
            if language not in LANGUAGES:
                raise ValueError("请选择支持的语音语言。")
            if not self._state["ready"]:
                raise ValueError("请先下载并校验语音模型。")
            executable = self._engine.executable("ffmpeg")
            if path is not None and not path.is_file():
                raise ValueError("找不到所选文件，请重新选择。")
            if self._worker is not None:
                raise ValueError("已有语音任务正在运行。")
            self._finish = self._context.Event()
            self._session += 1
            self._segments.clear()

            def work():
                with self._awake._task("语音转写", keep_awake):
                    if url:
                        # The parent owns the directory even if a blocked network worker must be killed.
                        with TemporaryDirectory(prefix="toolbox-speech-") as directory:
                            return self._listen(None, language, executable, url, directory)
                    return self._listen(path, language, executable)

            name = "网络视频" if url else (path.name if path else "麦克风录音")
            self._start("resolving" if url else "opening", work, name=name,
                        export_name=None, percent=None, seconds=0, elapsed=0)

    def finish_recording(self):
        with self._lock:
            if self._state["stage"] == "recording":
                self._finish.set()
                self._update(stage="finishing")

    def cancel(self, task_id=None):
        with self._lock:
            super().cancel(task_id)
            if self._worker is not None and self._state["ready"]:
                self._update(stage="stopping")

    def _listen(self, path, language, executable, url=None, directory=None):
        receiver, sender = self._context.Pipe(duplex=False)
        abort = self._context.Event()
        process = self._context.Process(target=speech_worker, daemon=True,
                                        args=(sender, self._finish, self._directory / model.WHISPER.filename,
                                              path, language, executable, abort, url, directory))
        terminal = None
        try:
            process.start()
            sender.close()
            while True:
                model.check_cancel(self._cancel)
                try:
                    if not receiver.poll(0.1):
                        continue
                    event = receiver.recv()
                except (BrokenPipeError, EOFError):
                    break
                if event.get("stage") in ("done", "error"):
                    terminal = event
                    break
                with self._lock:
                    model.check_cancel(self._cancel)
                    if "segment" in event:
                        self._segments.append(event.pop("segment"))
                    self._update(**event)
        finally:
            sender.close()
            if process.is_alive():
                if self._cancel.is_set() or terminal is None:
                    abort.set()
                process.join(timeout=1)
            if process.is_alive():
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                                   capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
                else:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass  # The worker may still be starting its own session.
                if process.is_alive():
                    process.terminate()
                process.join()
            receiver.close()
            exitcode = process.exitcode
            process.close()
        if exitcode or terminal is None:
            raise RuntimeError("语音引擎意外退出，请重新转写。")
        return terminal

    def _close(self):
        with self._lock:
            worker = self._worker
            self.cancel()
        if worker:
            worker.join()

    def _export_text(self, kind, session=None):
        if kind not in ("txt", "srt"):
            raise ValueError("请选择 TXT 或 SRT 格式。")
        with self._lock:
            if session is not None and session != self._session:
                raise ValueError("转写结果已更换，请刷新。")
            if not self._segments:
                raise ValueError("暂无可导出的转写结果。")
            name = self._state.get("export_name") or Path(self._state["name"]).stem
            segments = self._segments.copy()
        lines = []
        for index, segment in enumerate(segments, 1):
            if kind == "srt":
                if index > 1:
                    lines.append("")
                lines.extend((str(index), f"{srt_time(segment['start'])} --> {srt_time(segment['end'])}"))
            lines.append(segment["text"])
        return f"{name}.{kind}", "\n".join(lines) + "\n"

    def export(self, kind, session=None):
        name, text = self._export_text(kind, session)
        from webview import FileDialog

        files = self._dialog(FileDialog.SAVE, save_filename=name,
                             file_types=(f"{kind.upper()} (*.{kind})",))
        if not files:
            return False
        path = Path(files[0])
        if path.suffix.lower() != "." + kind:
            raise ValueError(f"请使用 .{kind} 扩展名保存。")
        with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete_on_close=False) as out:
            out.write(text)
            out.close()
            Path(out.name).replace(path)
        return True
