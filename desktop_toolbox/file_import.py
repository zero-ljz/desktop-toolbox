import sys
from contextlib import contextmanager
from pathlib import Path

from PIL import Image, ImageGrab


def clipboard_content():
    if sys.platform == "darwin":
        # Finder copies file URLs. Pillow's macOS clipboard reader only reads images.
        from AppKit import NSPasteboard, NSPasteboardURLReadingFileURLsOnlyKey
        from Foundation import NSURL

        urls = NSPasteboard.generalPasteboard().readObjectsForClasses_options_(
            [NSURL], {NSPasteboardURLReadingFileURLsOnlyKey: True})
        if urls:
            return [str(url.path()) for url in urls]
    try:
        return ImageGrab.grabclipboard()
    except OSError as exc:
        raise ValueError("无法读取剪贴板，请重新复制后再试。") from exc


def clipboard_files():
    source = clipboard_content()
    if isinstance(source, list) and source:
        return source
    if isinstance(source, Image.Image):
        source.close()
    raise ValueError("请先在文件管理器中复制要导入的文件。")


def single_file(paths):
    if len(paths) != 1:
        raise ValueError("请一次导入一个文件。")
    if not paths[0] or not Path(paths[0]).is_file():
        raise ValueError("无法读取文件，请从文件管理器拖入或复制本地文件。")
    return Path(paths[0])


@contextmanager
def input_image(paths):
    source = clipboard_content() if paths is None else paths
    if isinstance(source, Image.Image):
        image, name = source, "剪贴板图片"
    elif isinstance(source, (tuple, list)):
        path = single_file(source)
        try:
            image = Image.open(path, formats=("PNG", "JPEG"))
        except (OSError, Image.DecompressionBombError) as exc:
            raise ValueError("无法打开图片，请选择完整的 PNG 或 JPEG 文件。") from exc
        name = path.name
    else:
        raise ValueError("剪贴板中没有图片，请先截图或复制一张图片。")
    with image:
        yield image, name
