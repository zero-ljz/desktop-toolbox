"""Install aria2 when available and manage a private JSON-RPC process."""

import json
import os
import platform
import secrets
import shutil
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from . import model
from .process_env import external_environment
from .task import ModelTask


RELEASE = "release-1.37.0"
WINDOWS_BUILD = "aria2-1.37.0-win-64bit-build1"
WINDOWS_ARCHIVE = model.ModelFile(
    WINDOWS_BUILD + ".zip", 2475379,
    "67d015301eef0b612191212d564c5bb0a14b5b9c4796b76454276a4d28d9b288",
    f"https://github.com/aria2/aria2/releases/download/{RELEASE}/{WINDOWS_BUILD}.zip",
)
WINDOWS_EXE = model.ModelFile(
    "aria2c.exe", 5649408,
    "be2099c214f63a3cb4954b09a0becd6e2e34660b886d4c898d260febfe9d70c2",
    WINDOWS_ARCHIVE.url,
)


class WindowsAria2(ModelTask):
    def __init__(self, directory):
        self.executable = directory / WINDOWS_EXE.filename
        self._part = directory / (WINDOWS_ARCHIVE.filename + ".part")
        super().__init__(directory, WINDOWS_EXE)

    def _received_sizes(self):
        try:
            return [min(self._part.stat().st_size, WINDOWS_ARCHIVE.size)]
        except FileNotFoundError:
            return [0]

    def _download(self):
        self._directory.mkdir(parents=True, exist_ok=True)
        model.fetch(self._part, self._cancel, self._update, WINDOWS_ARCHIVE)
        self._update(stage="verifying")
        if not model.verified(self._part, self._cancel, WINDOWS_ARCHIVE):
            self._part.unlink(missing_ok=True)
            self._update(received=0)
            raise ValueError("aria2 下载包校验失败，请重试。")
        with NamedTemporaryFile(dir=self._directory, delete=False) as temp:
            path = Path(temp.name)
        try:
            with zipfile.ZipFile(self._part) as archive, archive.open(f"{WINDOWS_BUILD}/aria2c.exe") as source:
                with path.open("wb") as output:
                    shutil.copyfileobj(source, output)
            if not model.verified(path, self._cancel, WINDOWS_EXE):
                raise ValueError("aria2 程序校验失败，请重试。")
            path.replace(self.executable)
        finally:
            path.unlink(missing_ok=True)
        self._part.unlink(missing_ok=True)
        return dict(stage="idle", ready=True, received=WINDOWS_ARCHIVE.size)


class Aria2Runtime:
    def __init__(self, directory):
        self.installer = None
        if sys.platform == "win32" and platform.machine().lower() in ("amd64", "x86_64"):
            self.installer = WindowsAria2(directory / RELEASE)
        self._system = None
        self.refresh()

    def refresh(self):
        path = os.environ.get("PATH", "")
        if sys.platform == "darwin":
            path = os.pathsep.join((path, "/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin"))
        elif sys.platform.startswith("linux"):
            path = os.pathsep.join((path, "/usr/local/bin", "/usr/bin", "/bin"))
        program = shutil.which("aria2c.exe" if os.name == "nt" else "aria2c", path=path)
        self._system = Path(program).absolute() if program else None

    def executable(self):
        if self.installer and self.installer.status()["ready"] and self.installer.executable.is_file():
            return self.installer.executable
        return self._system if self._system and self._system.is_file() else None

    def status(self):
        state = self.installer.status() if self.installer else {}
        hint = "安装 aria2 后点击重新检测。"
        if sys.platform == "darwin":
            hint = "使用 Homebrew 安装 aria2（brew install aria2），然后点击重新检测。"
        elif sys.platform.startswith("linux"):
            hint = "使用发行版的包管理器安装 aria2，例如 sudo apt install aria2，然后点击重新检测。"
        return {"ready": self.executable() is not None, "installable": self.installer is not None,
                "stage": state.get("stage", "idle"), "received": state.get("received", 0),
                "size": WINDOWS_ARCHIVE.size, "error": state.get("error", ""), "hint": hint}


class Aria2Error(ValueError):
    pass


class Aria2Process:
    def __init__(self, executable, directory, concurrency, speed):
        self._process = None
        self._token = "token:" + secrets.token_urlsafe(32)
        self._opener = build_opener(ProxyHandler({}))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self._url = f"http://127.0.0.1:{port}/jsonrpc"
        command = [str(executable), "--no-conf=true", "--enable-rpc=true", "--rpc-listen-all=false",
                   "--rpc-allow-origin-all=false", f"--rpc-listen-port={port}",
                   "--rpc-secret=" + self._token.removeprefix("token:"), "--rpc-max-request-size=8M",
                   f"--stop-with-process={os.getpid()}", "--quiet=true", "--max-download-result=200",
                   f"--max-concurrent-downloads={concurrency}", f"--max-overall-download-limit={speed}",
                   "--auto-file-renaming=false", "--allow-overwrite=false", "--continue=true",
                   "--always-resume=false", "--follow-torrent=false", "--follow-metalink=false",
                   "--file-allocation=none", "--max-connection-per-server=4", "--split=4",
                   "--max-tries=3", "--retry-wait=2", "--connect-timeout=15", "--timeout=45",
                   "--auto-save-interval=3", "--bt-save-metadata=true", "--bt-load-saved-metadata=true",
                   "--check-integrity=true", "--seed-time=0", "--enable-dht=true",
                   f"--dht-file-path={directory / 'dht.dat'}", "--enable-dht6=true",
                   f"--dht-file-path6={directory / 'dht6.dat'}"]
        self._process = subprocess.Popen(command, cwd=directory, stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                         env=external_environment(),
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            for _ in range(25):
                if self._process.poll() is not None:
                    break
                try:
                    version = self.call("getVersion")
                except (OSError, Aria2Error):
                    time.sleep(0.08)
                else:
                    self.features = version.get("enabledFeatures", [])
                    return
            raise OSError("aria2 启动失败，请检查安装后重试。")
        except BaseException:
            self.close()
            raise

    def _request(self, payload):
        request = Request(self._url, json.dumps(payload).encode(), {"Content-Type": "application/json"})
        try:
            response = self._opener.open(request, timeout=1.5)
        except HTTPError as exc:
            response = exc  # aria2 sends JSON-RPC errors with HTTP 400.
        except URLError as exc:
            raise OSError("无法连接下载引擎。") from exc
        with response:
            try:
                return json.load(response)
            except ValueError as exc:
                raise OSError("下载引擎返回了无效响应。") from exc

    def call(self, method, *params):
        reply = self._request({"jsonrpc": "2.0", "id": 1, "method": "aria2." + method,
                               "params": [self._token, *params]})
        if "error" in reply:
            raise Aria2Error(reply["error"]["message"])
        return reply["result"]

    def snapshots(self, ids, keys):
        calls = [{"methodName": "aria2.tellStatus", "params": [self._token, gid, keys]} for gid in ids]
        response = self._request({"jsonrpc": "2.0", "id": 1, "method": "system.multicall", "params": [calls]})
        if "error" in response:
            raise Aria2Error(response["error"]["message"])
        return [item[0] if isinstance(item, list) else None for item in response["result"]]

    def close(self):
        if self._process and self._process.poll() is None:
            try:
                self.call("forceShutdown")
                self._process.wait(timeout=4)
            except (OSError, Aria2Error, subprocess.TimeoutExpired):
                if self._process.poll() is None:
                    self._process.kill()
                self._process.wait()
