import base64
import threading
from io import BytesIO


from . import model
from .file_import import input_image
from .task import ModelTask


class ImageTextTool(ModelTask):
    def __init__(self, directory, file_dialog):
        self._dialog = file_dialog
        self._engine = None
        self._engine_lock = threading.Lock()
        super().__init__(directory, *model.OCR.values())

    def configuration(self):
        return {"size": self._size}

    def _unload_model(self):
        self._engine = None

    def _require_models(self):
        if not self.status()["ready"]:
            raise ValueError("请先下载并校验图片识别模型。")
        if not all(path.is_file() for path, _ in self._files):
            self._update(stage="idle", ready=False, received=sum(self._received_sizes()))
            raise ValueError("图片识别模型文件已移除，请重新下载。")

    def open_file(self):
        self._require_models()
        from webview import FileDialog

        files = self._dialog(FileDialog.OPEN, file_types=("图片 (*.png;*.jpg;*.jpeg)",))
        if files:
            return self.import_files(files)

    def paste(self):
        return self.import_files(None)

    def import_files(self, paths):
        self._require_models()
        with input_image(paths) as (image, name):
            return self._recognize(image, name)

    def _recognize(self, source, name):
        from PIL import Image, ImageOps

        # pywebview runs bridge calls on background threads. Share one CPU engine.
        with self._engine_lock:
            self._require_models()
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
