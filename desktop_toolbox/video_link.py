"""Resolve one shared video link to temporary media for local transcription."""

import re
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit


def shared_url(text):
    if not isinstance(text, str):
        raise ValueError("请粘贴视频链接或含链接的分享文案。")
    urls = set()
    for match in re.finditer(r"""https?://[^\s<>"“”‘’【】《》，。！？；、（）]+""", text, re.I):
        url = match.group().rstrip(".,;!'")
        for opening, closing in (("(", ")"), ("[", "]")):
            while url.endswith(closing) and url.count(closing) > url.count(opening):
                url = url[:-1]
        try:
            if urlsplit(url).hostname:
                urls.add(url)
        except ValueError:
            continue
    if not urls:
        raise ValueError("未找到有效的 http 或 https 链接，请重新粘贴。")
    if len(urls) != 1:
        raise ValueError("文案中有多个链接，请一次粘贴一个视频链接。")
    return urls.pop()


def download_audio(url, directory, executable, report, abort):
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError, sanitize_filename

    last_percent = None

    def progress(event):
        nonlocal last_percent
        if abort.is_set():
            raise InterruptedError()
        total = event.get("total_bytes") or event.get("total_bytes_estimate")
        percent = min(100, int(100 * event.get("downloaded_bytes", 0) / total)) if total else None
        if percent != last_percent:
            report(percent=percent)
            last_percent = percent

    options = {
        "format": "bestaudio/best", "noplaylist": True,
        "extract_flat": "in_playlist", "playlist_items": "1",
        "paths": {"home": str(directory)}, "outtmpl": "media.%(ext)s",
        "ffmpeg_location": str(executable), "fixup": "never",
        "js_runtimes": {"deno": {}, "node": {}},
        "quiet": True, "noprogress": True, "no_warnings": True, "cachedir": False,
        "socket_timeout": 20, "progress_hooks": [progress],
    }
    try:
        with YoutubeDL(options) as downloader:
            info = downloader.extract_info(url, download=False)
            if not info or info.get("_type", "video") != "video":
                raise ValueError("请打开要转写的单个视频，再复制该视频的链接。")
            if info.get("live_status") in ("is_live", "is_upcoming") or info.get("is_live"):
                raise ValueError("请在直播结束并生成回放后，再粘贴回放链接。")
            if abort.is_set():
                raise InterruptedError()
            title = info.get("title") or "网络视频"
            filename = sanitize_filename(title)[:100].strip(". ") or "网络视频"
            if PureWindowsPath(filename).is_reserved():
                filename = "_" + filename
            report(stage="fetching", name=title, export_name=filename)
            downloader.process_info(info)
            path = Path(downloader.prepare_filename(info))
            if not path.is_file():
                raise ValueError("未能取得音视频文件，请检查链接后重试。")
            return path
    except DownloadError as exc:
        reason = str(exc).removeprefix("ERROR: ")
        if "sign in" in reason.lower() or "login required" in reason.lower():
            raise ValueError("网站要求登录或验证身份，请换用可公开访问的视频，或导入本地音视频文件。") from exc
        if "Unsupported URL" in reason:
            raise ValueError("当前版本无法解析这个链接，请复制具体的视频页面地址后重试。") from exc
        raise ValueError("无法获取视频，请确认链接可访问。" + reason) from exc
