"""Download and verify the two executables shared by the speech and media tools."""

import gzip
import os
import platform
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from filelock import FileLock, Timeout

from . import model
from .task import ModelTask


RELEASE = "b6.1.1"
BASE = f"https://github.com/eugeneware/ffmpeg-static/releases/download/{RELEASE}"
# Compressed and executable sizes and SHA-256 digests from the pinned release.
ASSETS = {
    "win32-x64": [
        ("ffmpeg", 29581307, "8883a3dffbd0a16cf4ef95206ea05283f78908dbfb118f73c83f4951dcc06d77",
         82797568, "04e1307997530f9cf2fe35cba2ca7e8875ca91da02f89d6c7243df819c94ad00"),
        ("ffprobe", 29521644, "f309e6223ad89d2fe54bccd420a7709b66fd27540674e92309578ed491a43c8d",
         82668032, "3a7e2dc003dc2cd1472827e4c7c4f056ae1ae0ae7c5bbc580c99b49827351ba4"),
    ],
    "darwin-arm64": [
        ("ffmpeg", 19246198, "8923876afa8db5585022d7860ec7e589af192f441c56793971276d450ed3bbfa",
         45568216, "a90e3db6a3fd35f6074b013f948b1aa45b31c6375489d39e572bea3f18336584"),
        ("ffprobe", 19207077, "d986a8ec7b030899fe66a8a288ed809a3543338705a3ce178cfb85869c5d80be",
         45528808, "bb2db6f5d8cef919da12fbf592119a987202a8c060a886f3cab091f9cab90b64"),
    ],
    "linux-arm64": [
        ("ffmpeg", 25568691, "754a678672298bc68156adff58aa7385a592c2b30b1d0ae8750c45c915c4bac0",
         51134160, "6bb182d0d75d23028db82e9e4f723ca69b853d055698486e6984ddb2c06fb8ce"),
        ("ffprobe", 25493573, "2ab6aba60ee84412dff9188720703376cb4e7aaf7e0b5e43aa8249f2acae5bf8",
         50994160, "d17ae9b4c297d48e2521ba14e417bb0537c6ff77c584cdbcd6bb0d8d0307a2e8"),
    ],
    "linux-x64": [
        ("ffmpeg", 29354986, "bfe8a8fc511530457b528c48d77b5737527b504a3797a9bc4866aeca69c2dffa",
         79826272, "e7e7fb30477f717e6f55f9180a70386c62677ef8a4d4d1a5d948f4098aa3eb99"),
        ("ffprobe", 29276839, "25d9b6ccb05e3d9de9e04e31e2506d8dd7f9f0418981965ac6df12e8d3afd067",
         79665792, "4f231a1960d83e403d08f7971e271707bec278a9ae18e21b8b5b03186668450d"),
    ],
}


class _Program(ModelTask):
    def __init__(self, directory, target, name, size, digest, exe_size, exe_digest):
        url = f"{BASE}/{name}-{target}"
        filename = name + (".exe" if os.name == "nt" else "")
        self.path = directory / filename
        self.archive = model.ModelFile(filename + ".gz", size, digest, url + ".gz", platform=target)
        self._part = directory / (self.archive.filename + ".part")
        self._exe = model.ModelFile(filename, exe_size, exe_digest, url, platform=target)
        super().__init__(directory, self._exe)

    def _cache_entries(self):
        yield self.path, self._part, self._directory / "install.lock"

    def _received_sizes(self):
        try:
            return [min(self._part.stat().st_size, self.archive.size)]
        except FileNotFoundError:
            return [0]

    def _check(self):
        if not model.verified(self.path, self._cancel, self._exe):
            raise ValueError(f"{self.path.name} 校验失败，请重新下载。")
        if os.name != "nt":
            self.path.chmod(0o755)
        self._update(stage="idle", ready=True, received=self.archive.size)

    def download(self):
        with self._lock:
            if not self._worker and not self._state["ready"]:
                super().download()

    def _download(self):
        self._directory.mkdir(parents=True, exist_ok=True)
        # Keep the original install lock so older windows can share cached files safely.
        lock = FileLock(str(self._directory / "install.lock"))
        while True:
            model.check_cancel(self._cancel)
            try:
                lock.acquire(timeout=0.2)
                break
            except Timeout:
                continue
        try:
            if not model.verified(self.path, self._cancel, self._exe):
                self._install()
            if os.name != "nt":
                self.path.chmod(0o755)
            self._update(stage="idle", ready=True, received=self.archive.size)
        finally:
            lock.release()

    def _install(self):
        model.fetch(self._part, self._cancel, self._update, self.archive)
        self._update(stage="verifying", received=self.archive.size)
        if not model.verified(self._part, self._cancel, self.archive):
            self._part.unlink(missing_ok=True)
            self._update(received=0)
            raise ValueError("FFmpeg 下载文件校验失败，请重新下载。")
        with NamedTemporaryFile(dir=self._directory, delete_on_close=False) as temp:
            with gzip.open(self._part, "rb") as source:
                while block := source.read(model.CHUNK):
                    model.check_cancel(self._cancel)
                    temp.write(block)
            temp.close()
            unpacked = Path(temp.name)
            if not model.verified(unpacked, self._cancel, self._exe):
                self._part.unlink(missing_ok=True)
                self._update(received=0)
                raise ValueError("FFmpeg 程序校验失败，请重新下载。")
            unpacked.chmod(0o755)
            unpacked.replace(self.path)
        self._part.unlink(missing_ok=True)


class FFmpegRuntime:
    def __init__(self, directory):
        target = f"{sys.platform}-{platform.machine().lower()}".replace("win32-amd64", "win32-x64")
        target = target.replace("linux-x86_64", "linux-x64").replace("linux-aarch64", "linux-arm64")
        self._directory = directory / RELEASE / target
        self._programs = {asset[0]: _Program(self._directory, target, *asset) for asset in ASSETS.get(target, [])}

    def _required(self, name):
        return [self._programs[name]] if name in self._programs else list(self._programs.values())

    def status(self, name=None):
        programs = self._required(name)
        snapshots = [program.status() for program in programs]
        stages = {s["stage"] for s in snapshots}
        priority = ("downloading", "connecting", "verifying", "checking", "error", "paused")
        missing = [p.path.stem for p, s in zip(programs, snapshots) if not s["ready"]]
        error = next((s["error"] for s in snapshots if s["error"]), "")
        return {
            "ready": bool(programs) and not missing, "missing": missing,
            "stage": next((s for s in priority if s in stages), "idle"),
            "size": sum(p.archive.size for p in programs),
            "received": sum(s["received"] for s in snapshots),
            "error": error if programs else "当前平台尚无可用的 FFmpeg 下载。",
        }

    def download(self, name=None):
        for program in self._required(name):
            program.download()

    def cancel(self, name=None):
        for program in self._required(name):
            program.cancel()

    def executable(self, name):
        program = self._programs.get(name)
        if not program or not program.status()["ready"] or not program.path.is_file():
            raise ValueError(f"请先下载并校验 {name}。")
        return program.path
