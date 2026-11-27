"""Image decoding and encoding shared by batch export and its preview."""

import base64
from io import BytesIO

from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError

FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}


def settings(options):
    if not isinstance(options, dict):
        raise ValueError("请选择图片导出设置。")
    fmt, edge, quality = (options.get(k) for k in ("format", "edge", "quality"))
    if not isinstance(fmt, str) or fmt not in FORMATS:
        raise ValueError("请选择 JPEG、PNG 或 WebP。")
    if type(edge) is not int or not 0 <= edge <= 32768:
        raise ValueError("最长边须为 1 至 32768 像素，或选择保留原尺寸。")
    if type(quality) is not int or not 1 <= quality <= 100:
        raise ValueError("画质须为 1 至 100 的整数。")
    return fmt, edge, quality


def open_image(stream):
    try:
        image = Image.open(stream, formats=list(FORMATS))
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
        raise ValueError("无法读取图片，请选择完整的 JPEG、PNG 或 WebP 文件。") from exc
    if getattr(image, "is_animated", False):
        image.close()
        raise ValueError("这是一张动图，请选择静态图片。")
    return image


def display_pixels(image):
    alpha = image.convert("RGBA").getchannel("A") if image.has_transparency_data else None
    if image.mode.startswith("I;16"):
        image = image.convert("I").point(lambda n: (n + 128) / 257).convert("L")
    profile = image.info.get("icc_profile")
    if profile:
        try:
            color = image
            if color.mode not in ("CMYK", "L", "RGB", "LAB"):
                color = image.convert("L" if image.mode == "LA" else "RGB")
            pixels = ImageCms.profileToProfile(color, BytesIO(profile), ImageCms.createProfile("sRGB"), outputMode="RGB")
        except (ImageCms.PyCMSError, OSError, ValueError):
            pixels = image.convert("RGB")
    else:
        pixels = image.convert("RGB")
    if alpha is not None:
        pixels.putalpha(alpha)
    pixels.info.clear()
    return pixels


def thumbnail(image):
    if image.mode not in ("RGB", "RGBA") or "transparency" in image.info or image.info.get("icc_profile"):
        image = display_pixels(image)
    width, height = image.size
    scale = min(1, 720 / max(width, height))
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    with image.resize(size, Image.Resampling.LANCZOS) as preview, BytesIO() as data:
        preview.save(data, "PNG")
        return "data:image/png;base64," + base64.b64encode(data.getbuffer()).decode("ascii")


def encode(source, dest, options, preview=False):
    fmt, edge, quality = options
    with open_image(source) as image:
        ImageOps.exif_transpose(image, in_place=True)
        if fmt == image.format == "PNG" and (not edge or max(image.size) <= edge):
            # Recompress screenshots and indexed artwork in their native pixel mode.
            pixels = image.copy()
            pixels.info = {k: image.info[k] for k in ("transparency", "icc_profile") if k in image.info}
        else:
            pixels = display_pixels(image)
    with pixels:
        before = thumbnail(pixels) if preview else None
        if edge:
            pixels.thumbnail((edge, edge), Image.Resampling.LANCZOS)
        if fmt == "JPEG" and pixels.mode == "RGBA":
            result = Image.new("RGB", pixels.size, "white")
            result.paste(pixels, mask=pixels.getchannel("A"))
        else:
            result = pixels
        with result:
            size = result.size
            params = {"optimize": True} if fmt == "PNG" else {"quality": quality}
            if fmt == "JPEG":
                params.update(optimize=True, progressive=True)
            result.save(dest, fmt, **params)
    info = {"width": size[0], "height": size[1], "bytes": dest.tell(), "format": fmt}
    if preview:
        dest.seek(0)
        with Image.open(dest) as output:
            info.update(before=before, after=thumbnail(output))
    return info
