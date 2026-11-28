import base64
import threading
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
from PIL import Image, ImageFilter, ImageOps

from . import model
from .file_import import input_image
from .task import ModelTask


def _data_url(image, fmt, **options):
    buffer = BytesIO()
    image.save(buffer, fmt, **options)
    data = base64.b64encode(buffer.getbuffer()).decode("ascii")
    return f"data:image/{fmt.lower()};base64,{data}"


def _fit_size(size, limit):
    scale = limit / max(size)
    return tuple(max(1, round(length * scale)) for length in size)


def _people(session, image):
    # The RTMDet export uses top-left aligned BGR input with right/bottom padding.
    width, height = _fit_size(image.size, 640)
    resized = image.resize((width, height), Image.Resampling.BILINEAR).convert("RGB")
    pixels = np.full((640, 640, 3), 114, dtype=np.float32)
    pixels[:height, :width] = np.asarray(resized)[:, :, ::-1]
    pixels -= (103.53, 116.28, 123.675)
    pixels /= (57.375, 57.12, 58.395)
    boxes, labels, masks = session.run(["dets", "labels", "masks"], {
        session.get_inputs()[0].name: pixels.transpose(2, 0, 1)[None],
    })
    masks = masks.reshape(-1, 640, 640)
    people = []
    for index in np.argsort(-boxes[0, :, 4]):
        if labels[0, index] == 0 and boxes[0, index, 4] >= 0.30:
            silhouette = masks[index, :height, :width] > 0.5
            people.append(Image.fromarray(silhouette))
    return people


def _inpaint(session, image, mask):
    left, top, right, bottom = mask.getbbox()
    # Include surrounding texture and keep a square field of view where possible.
    side = max(64, round(1.6 * max(right - left, bottom - top)))
    width, height = min(side, image.width), min(side, image.height)
    x = max(0, min((left + right - width) // 2, image.width - width))
    y = max(0, min((top + bottom - height) // 2, image.height - height))
    box = x, y, x + width, y + height
    size = _fit_size((width, height), 512)
    rgb = np.asarray(image.crop(box).convert("RGB").resize(size, Image.Resampling.LANCZOS))
    local_mask = mask.crop(box)
    selected = np.asarray(local_mask.resize(size, Image.Resampling.BOX)) > 0
    # Pad short dimensions at model resolution, even for extreme aspect ratios.
    pad = ((0, 512 - size[1]), (0, 512 - size[0]))
    rgb = np.pad(rgb, (*pad, (0, 0)), mode="edge")
    selected = np.pad(selected, pad, mode="edge")
    output = session.run(None, {
        "image": rgb.transpose(2, 0, 1)[None].astype(np.float32) / 255,
        "mask": selected[None, None].astype(np.float32),
    })[0][0, :, :size[1], :size[0]]
    patch = Image.fromarray(output.transpose(1, 2, 0).clip(0, 255).astype(np.uint8))
    patch = patch.resize((width, height), Image.Resampling.LANCZOS)
    if image.mode == "RGBA":
        patch.putalpha(image.getchannel("A").crop(box))
    result = image.copy()
    result.paste(patch, (x, y), local_mask)
    return result


class RemovalTool(ModelTask):
    def __init__(self, directory, file_dialog):
        super().__init__(directory, model.LAMA, model.PERSON)
        self._dialog = file_dialog
        self._edit_lock = threading.Lock()
        self._sessions = {}
        self._image = self._previous = None
        self._people = None
        self._edit_count = 0
        self._version = 0
        self._document = None

    def configuration(self):
        return {"size": self._size}

    def _unload_model(self):
        self._sessions.clear()
        self._people = None

    def _session(self, spec):
        path = self._directory / spec.filename
        if not self.status()["ready"]:
            raise ValueError("请先下载并校验消除模型。")
        if not path.is_file():
            self._sessions.clear()
            self._update(stage="idle", ready=False, received=sum(self._received_sizes()))
            raise ValueError("模型已移除，请重新下载。")
        if spec not in self._sessions:
            import onnxruntime as ort

            options = ort.SessionOptions()
            options.intra_op_num_threads = 4
            options.inter_op_num_threads = 1
            self._sessions[spec] = ort.InferenceSession(str(path), sess_options=options,
                                                      providers=["CPUExecutionProvider"])
        return self._sessions[spec]

    def _show(self, image, name, previous, edit_count):
        size = _fit_size(image.size, min(1536, max(image.size)))
        preview = image if image.size == size else image.resize(size, Image.Resampling.LANCZOS)
        url = _data_url(preview, "WEBP", quality=92)
        self._version += 1
        self._image, self._name, self._preview_size = image, name, size
        self._previous, self._edit_count, self._people = previous, edit_count, None
        self._document = {"preview": url, "previewSize": size, "size": image.size, "name": name,
                          "version": self._version, "canUndo": previous is not None, "edited": edit_count > 0}
        return self._document

    def current_document(self, version):
        with self._edit_lock:
            return self._document if version != self._version else None

    def _require_image(self, version):
        if self._image is None or self._version != version:
            raise ValueError("图片已更换，请重新选择。")

    def open_file(self):
        from webview import FileDialog

        files = self._dialog(FileDialog.OPEN, file_types=("图片 (*.png;*.jpg;*.jpeg)",))
        if files:
            return self.import_files(files)

    def import_files(self, paths):
        with self._edit_lock, input_image(paths) as (source, name):
            try:
                oriented = ImageOps.exif_transpose(source)
                image = oriented.convert("RGBA" if oriented.has_transparency_data else "RGB")
            except OSError as exc:
                raise ValueError("图片解码失败，请检查文件是否完整。") from exc
            return self._show(image, name, None, 0)

    def select_person(self, version, x, y):
        with self._edit_lock:
            self._require_image(version)
            if not (0 <= x < 1 and 0 <= y < 1):
                raise ValueError("请点击图片中的人物。")
            if self._people is None:
                self._people = _people(self._session(model.PERSON), self._image)
            for person in self._people:
                if person.getpixel((int(x * person.width), int(y * person.height))):
                    # Cover the anti-aliased outline and display the actual selection.
                    alpha = person.convert("L").filter(ImageFilter.MaxFilter(5))
                    alpha = alpha.resize(self._preview_size, Image.Resampling.NEAREST)
                    overlay = Image.new("RGB", alpha.size, "#eb3980")
                    overlay.putalpha(alpha)
                    return _data_url(overlay, "PNG")
            return None

    def remove(self, version, mask_data):
        with self._edit_lock:
            self._require_image(version)
            prefix = "data:image/png;base64,"
            if not isinstance(mask_data, str) or not mask_data.startswith(prefix):
                raise ValueError("无法读取选区，请重新涂抹。")
            raw = base64.b64decode(mask_data[len(prefix):], validate=True)
            with Image.open(BytesIO(raw), formats=("PNG",)) as overlay:
                if overlay.size != self._preview_size or "A" not in overlay.getbands():
                    raise ValueError("选区与当前图片不匹配。")
                mask = overlay.getchannel("A").point(lambda value: 255 if value >= 128 else 0)
            mask = mask.resize(self._image.size, Image.Resampling.NEAREST)
            if not mask.getbbox():
                raise ValueError("请先点选人物或涂抹要消除的区域。")
            if mask.getextrema()[0] == 255:
                raise ValueError("请保留一些背景，供模型填补选区。")
            result = _inpaint(self._session(model.LAMA), self._image, mask)
            return self._show(result, self._name, self._image, self._edit_count + 1)

    def undo(self, version):
        with self._edit_lock:
            self._require_image(version)
            if self._previous is None:
                raise ValueError("没有可撤销的消除操作。")
            return self._show(self._previous, self._name, None, self._edit_count - 1)

    def _export_image(self, version):
        with self._edit_lock:
            self._require_image(version)
            if not self._edit_count:
                raise ValueError("请先消除选区。")
            return f"{Path(self._name).stem}-已消除.png", self._image

    def export(self, version):
        name, image = self._export_image(version)
        from webview import FileDialog

        files = self._dialog(FileDialog.SAVE, file_types=("PNG (*.png)",),
                             save_filename=name)
        if not files:
            return False
        path = Path(files[0])
        if path.suffix.lower() != ".png":
            raise ValueError("请使用 .png 扩展名保存。")
        with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as out:
            image.save(out, "PNG")
            out.close()
            Path(out.name).replace(path)
        return True
