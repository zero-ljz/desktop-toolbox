"""Run yt-dlp in a process that can be stopped during network I/O or FFmpeg."""

import os
import time
from io import StringIO
from pathlib import Path

from .video_link import downloader_options

VIDEO_FORMATS = ("auto", "mp4", "mkv")
AUDIO_FORMATS = ("original", "mp3", "m4a", "flac", "wav")
HEIGHTS = (0, 2160, 1440, 1080, 720, 480, 360)
PLAYLIST_LIMIT = 100


def format_options(mode, container, height):
    if mode == "audio":
        processor = {"key": "FFmpegExtractAudio",
                     "preferredcodec": "best" if container == "original" else container}
        if container == "mp3":
            processor["preferredquality"] = "0"
        # Direct media URLs can leave codecs unknown until FFprobe reads the file.
        return {"format": "ba/b[acodec!=?none]", "postprocessors": [processor]}

    resolution = f"[height<=?{height}]" if height else ""
    video, combined = "bv*" + resolution, "b" + resolution
    selector = f"{video}+ba/{combined}/{video}"
    if container == "mp4":
        selector = f"{video}[ext=mp4]+ba[ext=m4a]/{combined}[ext=mp4]/{selector}"
    options = {"format": selector}
    if container != "auto":
        if container == "mkv":
            options["merge_output_format"] = "mkv"
        options["postprocessors"] = [{
            "key": "FFmpegVideoRemuxer" if container == "mkv" else "FFmpegVideoConvertor",
            "preferedformat": container,
        }]
    return options


def _entry(info):
    return info.get("extractor_key") or info.get("extractor"), info.get("id")


class DownloadLog:
    def __init__(self, has_cookies=False):
        self.count = 0
        self.reason = ""
        self.has_cookies = has_cookies
        self.douyin_forbidden = False

    def debug(self, _message):
        pass

    def warning(self, message):
        if "[Douyin]" in message and "HTTP Error 403" in message:
            self.douyin_forbidden = True

    def error(self, message):
        self.count += 1
        self.reason = message.removeprefix("ERROR: ").strip()[-1000:]

    def douyin_needs_browser(self):
        return "[Douyin]" in self.reason and "fresh cookies" in self.reason.lower()

    def summary(self):
        if not self.count:
            return ""
        reason = self.reason.lower()
        if "fresh cookies (not necessarily logged in)" in reason:
            if self.has_cookies and self.douyin_forbidden:
                return "已使用导入的 Cookies。抖音仍拒绝了 yt-dlp 的视频详情请求（HTTP 403）。"
            guidance = "抖音需要近期的网页 Cookies。请在桌面端「网站登录」导入刚从抖音网页导出的 cookies.txt，未登录的网页会话也可能适用。"
        elif "sign in" in reason or "login required" in reason or "cookies" in reason:
            guidance = "网站要求登录或验证身份。"
        elif "unsupported url" in reason:
            guidance = "当前解析器无法识别该网址，请检查是否为具体的媒体页面。"
        elif "requested format is not available" in reason:
            guidance = "所选画质或音视频类型不可用，请调整选项。"
        elif "drm" in reason:
            guidance = "媒体受 DRM 保护。"
        else:
            guidance = ""
        return " ".join(filter(None, (f"最近一条错误（共 {self.count} 条）。" if self.count > 1 else "",
                                      guidance, self.reason)))


def download_worker(sender, abort, directory, executable, url, options, completed, cookies):
    from yt_dlp import YoutubeDL
    from yt_dlp.extractor.tiktok import DouyinIE
    from yt_dlp.postprocessor.common import PostProcessor
    from yt_dlp.utils import DownloadError, MaxDownloadsReached

    log = DownloadLog(has_cookies=cookies is not None)
    last = 0
    limit = PLAYLIST_LIMIT if options["playlist"] else 1

    def report(**event):
        if abort.is_set():
            raise InterruptedError()
        sender.send(event)

    def match(info, *, incomplete):
        if abort.is_set():
            raise InterruptedError()
        if incomplete:
            return None
        if _entry(info) in completed:
            return "已经保存"
        if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
            log.error("请在直播结束并生成回放后下载。")
            return "等待直播回放"
        report(stage="resolving", name=info.get("title"), percent=None, speed=None, eta=None)

    def progress(event):
        nonlocal last
        if abort.is_set():
            raise InterruptedError()
        if event["status"] != "downloading":
            return
        now = time.monotonic()
        if now - last < 0.25:
            return
        last = now
        total = event.get("total_bytes") or event.get("total_bytes_estimate")
        percent = min(100, round(100 * event["downloaded_bytes"] / total, 1)) if total else None
        report(stage="downloading", percent=percent, speed=event.get("speed"), eta=event.get("eta"))

    def processing(event):
        if event["status"] == "started":
            report(stage="processing", percent=None, speed=None, eta=None)

    class SaveResult(PostProcessor):
        def run(self, info):
            entry = _entry(info)
            report(file=Path(info["filepath"]).name, entry=entry)
            completed.add(entry)
            return [], info

    try:
        if os.name != "nt":
            os.setsid()
        settings = {
            **downloader_options(executable),
            **format_options(options["mode"], options["format"], options["height"]),
            "noplaylist": not options["playlist"], "playlist_items": f"1:{limit}",
            "max_downloads": limit, "extract_flat": "discard_in_playlist",
            "paths": {"home": str(directory)}, "windowsfilenames": True,
            "outtmpl": "%(autonumber)06d - %(title).85B [%(id).36B].%(ext)s",
            "ignoreerrors": options["playlist"], "logger": log, "match_filter": match,
            "retries": 3, "fragment_retries": 3, "skip_unavailable_fragments": False,
            "progress_hooks": [progress], "postprocessor_hooks": [processing],
        }
        if cookies is not None:
            settings["cookiefile"] = StringIO(cookies, newline=None)
        can_use_browser = DouyinIE.suitable(url)
        with YoutubeDL(settings) as downloader:
            downloader.add_post_processor(SaveResult(), when="after_move")
            try:
                downloader.extract_info(url)
            except MaxDownloadsReached:
                pass
            except DownloadError:
                if not (can_use_browser and log.douyin_needs_browser()):
                    raise
        if can_use_browser and log.douyin_needs_browser():
            from .douyin_browser import browser_video_detail

            log = DownloadLog()
            report(stage="browser_resolving")
            video_id = DouyinIE._match_id(url)
            detail = browser_video_detail(video_id, abort)
            # The browser returns public metadata. Keep the imported session out of this download.
            settings.pop("cookiefile", None)
            settings["logger"] = log
            with YoutubeDL(settings) as downloader:
                downloader.add_post_processor(SaveResult(), when="after_move")
                extractor = downloader.get_info_extractor("Douyin")
                info = extractor._parse_aweme_video_app(detail)
                info["http_headers"] = {"Referer": f"https://www.douyin.com/video/{video_id}"}
                downloader.add_default_extra_info(info, extractor, url)
                try:
                    downloader.process_ie_result(info)
                except MaxDownloadsReached:
                    pass
        report(error=log.summary())
    except InterruptedError:
        pass
    except Exception as exc:
        if not log.count:
            log.error(str(exc) or type(exc).__name__)
        if not abort.is_set():
            sender.send({"error": log.summary()})
    finally:
        sender.close()
