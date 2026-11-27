import multiprocessing
from pathlib import Path
from tempfile import NamedTemporaryFile

import webview

from . import model
from .file_import import clipboard_files, single_file
from .task import ModelTask
from .transcription import speech_worker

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
    def __init__(self, directory, file_dialog, engine):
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

    def open_file(self, language):
        files = self._dialog(webview.FileDialog.OPEN, file_types=(MEDIA_FILTER, "所有文件 (*.*)"))
        if files:
            self.import_files(files, language)

    def import_files(self, paths, language):
        path = single_file(clipboard_files() if paths is None else paths)
        self._begin(path, language)

    def record(self, language):
        self._begin(None, language)

    def _begin(self, path, language):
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
            self._start("opening", lambda: self._listen(path, language, executable),
                        name=path.name if path else "麦克风录音", seconds=0, elapsed=0)

    def finish_recording(self):
        with self._lock:
            if self._state["stage"] == "recording":
                self._finish.set()
                self._update(stage="finishing")

    def _listen(self, path, language, executable):
        receiver, sender = self._context.Pipe(duplex=False)
        abort = self._context.Event()
        process = self._context.Process(target=speech_worker, daemon=True,
                                        args=(sender, self._finish, self._directory / model.WHISPER.filename,
                                              path, language, executable, abort))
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
                    if "segment" in event:
                        self._segments.append(event.pop("segment"))
                    self._update(**event)
            process.join()
            if process.exitcode or terminal is None:
                raise RuntimeError("语音引擎意外退出，请重新转写。")
            self._update(**terminal)
        finally:
            sender.close()
            receiver.close()
            abort.set()
            if process.is_alive():
                process.join(timeout=1)
            if process.is_alive():
                process.terminate()
                process.join()
            process.close()

    def export(self, kind):
        if kind not in ("txt", "srt"):
            raise ValueError("请选择 TXT 或 SRT 格式。")
        with self._lock:
            if not self._segments:
                raise ValueError("暂无可导出的转写结果。")
            name = Path(self._state["name"]).stem
            segments = self._segments.copy()
        files = self._dialog(webview.FileDialog.SAVE, save_filename=f"{name}.{kind}",
                             file_types=(f"{kind.upper()} (*.{kind})",))
        if not files:
            return False
        path = Path(files[0])
        if path.suffix.lower() != "." + kind:
            raise ValueError(f"请使用 .{kind} 扩展名保存。")
        with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete_on_close=False) as out:
            for index, segment in enumerate(segments, 1):
                if kind == "srt":
                    if index > 1:
                        out.write("\n")
                    out.write(f"{index}\n{srt_time(segment['start'])} --> {srt_time(segment['end'])}\n")
                out.write(segment["text"] + "\n")
            out.close()
            Path(out.name).replace(path)
        return True
