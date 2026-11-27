import base64
import threading
from io import BytesIO
from pathlib import Path

import webview

from . import model
from .task import ModelTask


class ImageTextTool(ModelTask):
    def __init__(self, directory, file_dialog):
        self._dialog = file_dialog
        self._engine = None
        self._engine_lock = threading.Lock()
        super().__init__(directory, *model.OCR.values())

    def configuration(self):
        return {"size": self._size}

    def _require_models(self):
        if not self.status()["ready"]:
            raise ValueError("请先下载并校验图片识别模型。")
        if not all(path.is_file() for path, _ in self._files):
            self._update(stage="idle", ready=False, received=sum(self._received_sizes()))
            raise ValueError("图片识别模型文件已移除，请重新下载。")

    def open_file(self):
        self._require_models()
        files = self._dialog(webview.FileDialog.OPEN, file_types=("图片 (*.png;*.jpg;*.jpeg)",))
        if files:
            return self._from_file(Path(files[0]))

    def paste(self):
        self._require_models()
        from PIL import ImageGrab

        try:
            source = ImageGrab.grabclipboard()
        except OSError as exc:
            raise ValueError("无法读取剪贴板，请重新复制图片后再试。") from exc
        if isinstance(source, list):
            if len(source) != 1:
                raise ValueError("请一次复制一张 PNG 或 JPEG 图片。")
            return self._from_file(Path(source[0]))
        if source is None:
            raise ValueError("剪贴板中没有图片，请先截图或复制一张图片。")
        with source:
            return self._recognize(source, "剪贴板图片")

    def _from_file(self, path):
        from PIL import Image, UnidentifiedImageError

        try:
            source = Image.open(path, formats=("PNG", "JPEG"))
        except UnidentifiedImageError as exc:
            raise ValueError("无法识别图片格式，请选择完整的 PNG 或 JPEG 文件。") from exc
        except OSError as exc:
            raise ValueError("无法打开图片，请检查文件是否存在且可读取。") from exc
        with source:
            return self._recognize(source, path.name)

    def _recognize(self, source, name):
        from PIL import Image, ImageOps

        # pywebview runs bridge calls on background threads. Share one CPU engine.
        with self._engine_lock:
            try:
                source.thumbnail((2000, 2000), Image.Resampling.LANCZOS)
                image = ImageOps.exif_transpose(source)
                image = image.convert("RGBA" if image.has_transparency_data else "RGB")
            except OSError as exc:
                raise ValueError("图片解码失败，请检查文件是否完整。") from exc

            if self._engine is None:
                from rapidocr import RapidOCR

                self._engine = RapidOCR(params={
                    **{f"{stage}.model_path": str(self._directory / spec.filename)
                       for stage, spec in model.OCR.items()},
                    "EngineConfig.onnxruntime.intra_op_num_threads": 4,
                    "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                    "Global.log_level": "warning",
                })
            result = self._engine(image)
            # Keep text legible in the preview and limit the WebView bridge payload.
            preview = BytesIO()
            image.save(preview, format="WEBP", quality=90)
            encoded = base64.b64encode(preview.getbuffer()).decode("ascii")
            return {"name": name, "text": "\n".join(result.txts or ()),
                    "preview": "data:image/webp;base64," + encoded}
