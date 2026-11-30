"""Read video details returned to an isolated Chromium browser on douyin.com."""

import base64
import json
import os
import shutil
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

from .process_env import external_environment


def _chromium():
    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "chrome", "msedge"):
        if executable := shutil.which(name):
            return executable
    if os.name == "nt":
        roots = [Path(os.environ[key]) for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")
                 if key in os.environ]
        candidates = (root / executable for executable in (
            "Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"
        ) for root in roots)
    elif sys.platform == "darwin":
        candidates = (root / executable for executable in (
            "Google Chrome.app/Contents/MacOS/Google Chrome",
            "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "Chromium.app/Contents/MacOS/Chromium",
        ) for root in (Path("/Applications"), Path.home() / "Applications"))
    else:
        candidates = ()
    executable = next((path for path in candidates if path.is_file()), None)
    if not executable:
        raise ValueError("抖音的浏览器解析需要安装 Chrome、Edge 或 Chromium。")
    return executable


def _debug_port(profile, process, abort):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline and process.poll() is None:
        if abort.is_set():
            raise InterruptedError()
        with suppress(OSError, ValueError, IndexError):
            return int((profile / "DevToolsActivePort").read_text().splitlines()[0])
        abort.wait(0.1)
    raise ValueError("无法启动用于解析抖音的浏览器。")


def _read_detail(socket, url, video_id, abort):
    command = 0
    observing = set()
    pending = set()

    def send(method, **params):
        nonlocal command
        command += 1
        socket.send(json.dumps({"id": command, "method": method, "params": params}))
        return command

    send("Network.enable")
    send("Page.navigate", url=url)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if abort.is_set():
            raise InterruptedError()
        try:
            message = json.loads(socket.recv(timeout=0.25))
        except TimeoutError:
            continue
        if message.get("id") in pending:
            pending.remove(message["id"])
            result = message.get("result", {})
            body = result.get("body")
            if not body:
                continue
            with suppress(ValueError, UnicodeError):
                data = json.loads(base64.b64decode(body) if result.get("base64Encoded") else body)
                if isinstance(data, dict):
                    detail = data.get("aweme_detail")
                    if isinstance(detail, dict) and str(detail.get("aweme_id")) == video_id and detail.get("video"):
                        return detail
        if message.get("method") == "Network.responseReceived":
            params = message["params"]
            response = params["response"]
            request = urlsplit(response["url"])
            if (response["status"] == 200 and request.scheme == "https"
                    and request.hostname == "www.douyin.com" and request.path == "/aweme/v1/web/aweme/detail/"):
                observing.add(params["requestId"])
        elif message.get("method") == "Network.loadingFinished":
            request = message["params"]["requestId"]
            if request in observing:
                observing.remove(request)
                pending.add(send("Network.getResponseBody", requestId=request))
    raise ValueError("浏览器未取得抖音视频详情。请确认这条视频能在未登录的浏览器中播放。")


def browser_video_detail(video_id, abort):
    from websockets.exceptions import ConnectionClosed
    from websockets.sync.client import connect

    executable = _chromium()
    with TemporaryDirectory(prefix="toolbox-douyin-", ignore_cleanup_errors=True) as temporary:
        profile = Path(temporary)
        process = subprocess.Popen([
            executable, "--headless", "--no-first-run", "--remote-debugging-address=127.0.0.1",
            "--remote-debugging-port=0", f"--user-data-dir={profile}", "about:blank",
        ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=external_environment(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            port = _debug_port(profile, process, abort)
            with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{port}/json/list", timeout=3) as response:
                tabs = json.load(response)
            page = next(tab for tab in tabs if tab["type"] == "page")
            address = f"ws://127.0.0.1:{port}/devtools/page/{page['id']}"
            with connect(address, proxy=None, open_timeout=3, close_timeout=0.5, max_size=8 * 1024 * 1024) as socket:
                try:
                    return _read_detail(socket, f"https://www.douyin.com/video/{video_id}", video_id, abort)
                finally:
                    with suppress(OSError, ConnectionClosed):
                        socket.send('{"id":0,"method":"Browser.close"}')
        finally:
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
