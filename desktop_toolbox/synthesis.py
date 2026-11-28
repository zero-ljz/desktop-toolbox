import base64
import os
import shutil
import subprocess
import sys
import tarfile
import time
import wave
import zipfile
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory


from . import model
from .process_env import external_environment
from .synthesis_model import ENGINE, WEIGHTS
from .task import ModelTask


SPEAKERS = {
    "Vivian": "Vivian · 明亮女声", "Serena": "Serena · 柔和女声",
    "Uncle_Fu": "Uncle Fu · 醇厚男声", "Dylan": "Dylan · 北京男声",
    "Eric": "Eric · 四川男声", "Ryan": "Ryan · 英语男声", "Aiden": "Aiden · 英语男声",
    "Ono_Anna": "Ono Anna · 日语女声", "Sohee": "Sohee · 韩语女声",
}
LANGUAGES = {"auto": "自动", "chinese": "中文", "english": "英语", "japanese": "日语",
             "korean": "韩语", "french": "法语", "german": "德语", "spanish": "西班牙语",
             "italian": "意大利语", "portuguese": "葡萄牙语", "russian": "俄语"}
MAX_CHARS = 2000
MAX_INSTRUCTION = 300


def _runtime_error():
    if sys.platform == "linux":
        try:
            version = tuple(map(int, os.confstr("CS_GNU_LIBC_VERSION").split()[1].split(".")))
        except (AttributeError, IndexError, OSError, ValueError):
            version = ()
        # The pinned upstream Linux executable and libggml-base require GLIBC_2.43.
        if version < (2, 43):
            return "当前系统暂不支持语音合成：上游 Linux 引擎需要 glibc 2.43 或更高版本。"
    return ""


def _unpack_cli(archive, directory):
    # Only materialize the executable and its adjacent runtime libraries.
    if sys.platform == "linux":
        with tarfile.open(archive, "r:gz") as bundle:
            members = []
            for member in bundle:
                name = member.name.removeprefix("./")
                if "/" not in name and (name == "audiocpp_cli" or
                                        (name.startswith("lib") and ".so" in name)):
                    members.append(member)
            bundle.extractall(directory, members=members, filter="data")
        cli = directory / "audiocpp_cli"
        cli.chmod(0o700)
        return cli
    if sys.platform == "darwin":
        cli = directory / "audiocpp_cli"
        with tarfile.open(archive, "r:gz") as bundle:
            with bundle.extractfile("./audiocpp_cli") as source, cli.open("wb") as out:
                shutil.copyfileobj(source, out)
        cli.chmod(0o700)
        return cli
    with zipfile.ZipFile(archive) as bundle:
        for name in bundle.namelist():
            if Path(name).name == name and (name == "audiocpp_cli.exe" or name.endswith(".dll")):
                bundle.extract(name, directory)
    return directory / "audiocpp_cli.exe"


class SynthesisTool(ModelTask):
    def __init__(self, directory, file_dialog):
        self._native_cli = None
        if ENGINE is None:
            self._native_cli = shutil.which(os.environ.get("TOOLBOX_AUDIOCPP_CLI") or "audiocpp_cli")
            if self._native_cli:
                self._native_cli = Path(self._native_cli).resolve()
            self._unavailable = "" if self._native_cli else (
                "请安装 Linux ARM64 版 audio.cpp v0.9.6，并将 audiocpp_cli 加入 PATH "
                "或通过 TOOLBOX_AUDIOCPP_CLI 指定路径。"
            )
        else:
            self._unavailable = _runtime_error()
        self._dialog = file_dialog
        self._audio = b""
        self._version = 0
        self._process = None
        super().__init__(directory, *(WEIGHTS if ENGINE is None else (ENGINE, *WEIGHTS)))

    def configuration(self):
        return {"size": self._size, "speakers": list(SPEAKERS.items()), "languages": list(LANGUAGES.items()),
                "backend": "Metal" if sys.platform == "darwin" else "CPU",
                "supported": not self._unavailable,
                "maxChars": MAX_CHARS, "maxInstruction": MAX_INSTRUCTION}

    def status(self):
        state = super().status()
        if self._unavailable:
            state.update(ready=False, stage="unavailable", error=self._unavailable)
        return state

    def download(self):
        if self._unavailable:
            raise ValueError(self._unavailable)
        return super().download()

    def synthesize(self, text, speaker, language, instruction):
        if self._unavailable:
            raise ValueError(self._unavailable)
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARS or "\0" in text:
            raise ValueError(f"请输入 1 至 {MAX_CHARS} 个有效字符。")
        if not isinstance(instruction, str) or len(instruction) > MAX_INSTRUCTION or "\0" in instruction:
            raise ValueError(f"语气说明最多 {MAX_INSTRUCTION} 个字符。")
        if speaker not in SPEAKERS or language not in LANGUAGES:
            raise ValueError("请选择支持的音色和语言。")
        with self._lock:
            if not self._state["ready"]:
                raise ValueError("请先下载并校验语音合成模型。")
            return self._start("loading", lambda: self._generate(text.strip(), speaker, language, instruction.strip()))

    def _generate(self, text, speaker, language, instruction):
        started = time.monotonic()
        if any(not path.is_file() or path.stat().st_size != spec.size for path, spec in self._files):
            self._update(ready=False, received=sum(self._received_sizes()))
            raise ValueError("模型文件已移除或不完整，请重新下载。")
        with TemporaryDirectory(prefix="toolbox-tts-") as tmp:
            directory = Path(tmp)
            cli = self._native_cli or _unpack_cli(self._directory / ENGINE.filename, directory)
            result = directory / "speech.wav"
            command = [str(cli), "--task", "tts", "--family", "qwen3_tts", "--model", str(self._directory.resolve()),
                       "--backend", "metal" if sys.platform == "darwin" else "cpu", "--speaker", speaker,
                       "--text-chunk-size", "120", "--text", text, "--out", "speech.wav"]
            if language != "auto":
                command.extend(["--language", language])
            if instruction:
                command.extend(["--instruct", instruction])
            log_path = directory / "engine.log"
            with log_path.open("wb") as log:
                with self._lock:
                    model.check_cancel(self._cancel)
                    self._process = subprocess.Popen(command, cwd=directory, stdin=subprocess.DEVNULL, stdout=log,
                                                     stderr=subprocess.STDOUT,
                                                     env=external_environment(directory),
                                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    self._update(stage="synthesizing")
                try:
                    code = self._process.wait()
                finally:
                    with self._lock:
                        self._process = None
            model.check_cancel(self._cancel)
            if code or not result.is_file():
                detail = log_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()
                raise RuntimeError("语音合成失败。" + (detail[-1][:300] if detail else f"引擎退出码 {code}"))
            with wave.open(str(result), "rb") as wav:
                duration = wav.getnframes() / wav.getframerate()
            if not duration:
                raise ValueError("模型生成了空音频，请调整文本后重试。")
            data = result.read_bytes()
        with self._lock:
            model.check_cancel(self._cancel)
            self._audio = data
            self._version += 1
            self._update(stage="done", version=self._version, audioSize=len(data), duration=round(duration, 1),
                         elapsed=round(time.monotonic() - started, 1))

    def cancel(self, task_id=None):
        with self._lock:
            super().cancel(task_id)
            if self._process is not None and self._process.poll() is None:
                self._process.kill()

    def _result(self, version):
        with self._lock:
            if not self._audio or version != self._version:
                raise ValueError("合成结果已更换，请重新选择。")
            return self._audio

    def audio_chunk(self, version, offset):
        data = self._result(version)
        if type(offset) is not int or not 0 <= offset < len(data):
            raise ValueError("无效的音频位置。")
        return base64.b64encode(data[offset:offset + 384 * 1024]).decode("ascii")

    def export(self, version):
        data = self._result(version)
        from webview import FileDialog

        files = self._dialog(FileDialog.SAVE, save_filename="合成语音.wav", file_types=("WAV 音频 (*.wav)",))
        if not files:
            return False
        path = Path(files[0])
        if path.suffix.lower() != ".wav":
            raise ValueError("请使用 .wav 扩展名保存。")
        with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as out:
            out.write(data)
            out.close()
            os.replace(out.name, path)
        return True
