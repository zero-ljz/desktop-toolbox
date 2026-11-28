import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from urllib.request import Request, urlopen

from filelock import FileLock, Timeout


@dataclass(frozen=True)
class ModelFile:
    filename: str
    size: int
    sha256: str
    url: str
    platform: str = "any"


TRANSLATION = ModelFile(
    "Hy-MT2-1.8B-Q6_K.gguf", 1_474_785_120,
    "d98fe604dec1f28f58f80d7d560f7177e584d3b8e5835862687660e5ff97cb40",
    "https://huggingface.co/tencent/Hy-MT2-1.8B-GGUF/resolve/a0c709d9fac510f2c807aa3af52872340dc37a4a/Hy-MT2-1.8B-Q6_K.gguf?download=true",
)
WHISPER = ModelFile(
    "ggml-small-q5_1.bin", 190_085_487,
    "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb",
    "https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-small-q5_1.bin?download=true",
)
LAMA = ModelFile(
    "lama_fp32.onnx", 208_044_816,
    "1faef5301d78db7dda502fe59966957ec4b79dd64e16f03ed96913c7a4eb68d6",
    "https://huggingface.co/Carve/LaMa-ONNX/resolve/c3c0c9e468934d62e79c329e35d82dd09ff8c444/lama_fp32.onnx",
)
PERSON = ModelFile(
    "rtmdet-ins_s_640x640.onnx", 43_236_976,
    "9cd1787fbf3eb2bd64cc2d8154f41c036f5484b85599e1cbe0227a2dc5a4a08b",
    "https://huggingface.co/tori29umai/rtmdet-ins-onnx-person-masks/resolve/"
    "e5218e8d47d7c50077f27f9893a28e0ef2ad5656/models/s/rtmdet-ins_s_640x640.onnx",
)
OCR_BASE = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx"
OCR = {
    "Det": ModelFile("PP-OCRv6_det_small.onnx", 9_929_594,
                     "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
                     f"{OCR_BASE}/PP-OCRv6/det/PP-OCRv6_det_small.onnx"),
    "Cls": ModelFile("ch_ppocr_mobile_v2.0_cls_mobile.onnx", 585_532,
                     "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
                     f"{OCR_BASE}/PP-OCRv4/cls/ch_ppocr_mobile_v2.0_cls_mobile.onnx"),
    "Rec": ModelFile("PP-OCRv6_rec_small.onnx", 21_234_383,
                     "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
                     f"{OCR_BASE}/PP-OCRv6/rec/PP-OCRv6_rec_small.onnx"),
}
CHUNK = 1024 * 1024


class Cancelled(Exception):
    pass


def check_cancel(cancel: Event):
    if cancel.is_set():
        raise Cancelled()


def verified(path: Path, cancel: Event, spec: ModelFile) -> bool:
    if not path.is_file() or path.stat().st_size != spec.size:
        return False
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(4 * CHUNK):
            check_cancel(cancel)
            digest.update(block)
    return digest.hexdigest() == spec.sha256


def fetch(part: Path, cancel: Event, report, spec: ModelFile):
    offset = part.stat().st_size if part.exists() else 0
    if offset > spec.size:
        part.unlink()
        offset = 0
    if offset == spec.size:
        return
    if shutil.disk_usage(part.parent).free < spec.size - offset:
        raise ValueError("模型目录的剩余空间不足，请释放空间后继续。")
    headers = {"Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    request = Request(spec.url, headers=headers)
    with urlopen(request, timeout=30) as response:
        if response.status == 206:
            expected = f"bytes {offset}-{spec.size - 1}/{spec.size}"
            if response.headers.get("Content-Range") != expected:
                raise ValueError("服务器返回了不匹配的文件范围，请重新连接。")
        elif response.status == 200:
            offset = 0
        else:
            raise ValueError(f"下载服务返回 HTTP {response.status}。")
        length = response.headers.get("Content-Length")
        if length is not None and int(length) != spec.size - offset:
            raise ValueError("下载服务返回的模型大小与官方记录不符。")
        with part.open("ab" if offset else "wb") as out:
            report(stage="downloading", received=offset)
            while block := response.read(CHUNK):
                check_cancel(cancel)
                if offset + len(block) > spec.size:
                    raise ValueError("下载内容超过官方模型大小。")
                out.write(block)
                offset += len(block)
                report(received=offset)
    if offset != spec.size:
        raise OSError("下载连接已中断，可点击继续下载。")


def install(path: Path, cancel: Event, report, spec: ModelFile):
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    try:
        with FileLock(str(path) + ".lock", timeout=0):
            if verified(path, cancel, spec):
                return
            fetch(part, cancel, report, spec)
            report(stage="verifying")
            if not verified(part, cancel, spec):
                part.unlink(missing_ok=True)
                report(received=0)
                raise ValueError("SHA-256 校验失败，请重新下载模型。")
            check_cancel(cancel)
            part.replace(path)
    except Timeout:
        raise ValueError("另一个工具箱窗口正在处理模型，请稍后再试。") from None
