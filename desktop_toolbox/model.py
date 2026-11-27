import hashlib
import shutil
from pathlib import Path
from threading import Event
from urllib.request import Request, urlopen

from filelock import FileLock, Timeout

FILENAME = "Hy-MT2-1.8B-Q6_K.gguf"
SIZE = 1_474_785_120
SHA256 = "d98fe604dec1f28f58f80d7d560f7177e584d3b8e5835862687660e5ff97cb40"
REVISION = "a0c709d9fac510f2c807aa3af52872340dc37a4a"
URL = f"https://huggingface.co/tencent/Hy-MT2-1.8B-GGUF/resolve/{REVISION}/{FILENAME}?download=true"
CHUNK = 1024 * 1024


class Cancelled(Exception):
    pass


def check_cancel(cancel: Event):
    if cancel.is_set():
        raise Cancelled()


def verified(path: Path, cancel: Event) -> bool:
    if not path.is_file() or path.stat().st_size != SIZE:
        return False
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(4 * CHUNK):
            check_cancel(cancel)
            digest.update(block)
    return digest.hexdigest() == SHA256


def fetch(part: Path, cancel: Event, report):
    offset = part.stat().st_size if part.exists() else 0
    if offset > SIZE:
        part.unlink()
        offset = 0
    if offset == SIZE:
        return
    if shutil.disk_usage(part.parent).free < SIZE - offset:
        raise ValueError("模型目录的剩余空间不足，请释放空间后继续。")
    headers = {"Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    request = Request(URL, headers=headers)
    with urlopen(request, timeout=30) as response:
        if response.status == 206:
            expected = f"bytes {offset}-{SIZE - 1}/{SIZE}"
            if response.headers.get("Content-Range") != expected:
                raise ValueError("服务器返回了不匹配的文件范围，请重新连接。")
        elif response.status == 200:
            offset = 0
        else:
            raise ValueError(f"下载服务返回 HTTP {response.status}。")
        length = response.headers.get("Content-Length")
        if length is not None and int(length) != SIZE - offset:
            raise ValueError("下载服务返回的模型大小与官方记录不符。")
        with part.open("ab" if offset else "wb") as out:
            report(stage="downloading", received=offset)
            while block := response.read(CHUNK):
                check_cancel(cancel)
                if offset + len(block) > SIZE:
                    raise ValueError("下载内容超过官方模型大小。")
                out.write(block)
                offset += len(block)
                report(received=offset)
    if offset != SIZE:
        raise OSError("下载连接已中断，可点击继续下载。")


def install(path: Path, cancel: Event, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".gguf.part")
    try:
        with FileLock(str(path) + ".lock", timeout=0):
            if verified(path, cancel):
                return
            fetch(part, cancel, report)
            report(stage="verifying")
            if not verified(part, cancel):
                part.unlink(missing_ok=True)
                report(received=0)
                raise ValueError("SHA-256 校验失败，请重新下载模型。")
            check_cancel(cancel)
            part.replace(path)
    except Timeout:
        raise ValueError("另一个工具箱窗口正在处理模型，请稍后再试。") from None
