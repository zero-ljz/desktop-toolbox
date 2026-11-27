"""Inspect local media and plan FFmpeg exports for the converter."""

import json
import math
import os
from dataclasses import dataclass, field


def input_args(path):
    if path is None:
        return ["-protocol_whitelist", "fd", "-i", "fd:"]
    return ["-protocol_whitelist", "file", "-i", str(path)]


def inspect_media(path, capture):
    entries = ("format=duration:stream=index,codec_type,codec_name,width,height,channels:"
               "stream_disposition=attached_pic,default:stream_tags=language,title")
    raw = capture(["ffprobe", "-v", "error", "-show_entries", entries,
                   "-of", "json", *input_args(path)])
    info = json.loads(raw)
    videos, audio = [], []
    for stream in info.get("streams", []):
        if stream["codec_type"] == "video" and not stream["disposition"].get("attached_pic"):
            videos.append(stream)
        if stream["codec_type"] == "audio":
            audio.append(stream)
    if not videos and not audio:
        raise ValueError("文件中没有可处理的音视频轨道。")
    video = max(videos, key=lambda s: s["disposition"].get("default", 0), default=None)
    duration = float(info.get("format", {}).get("duration", 0))
    return {"video": video, "audio": audio, "duration": duration if math.isfinite(duration) else 0}


def number(value, label):
    try:
        result = float(value)
    except (TypeError, ValueError):
        result = math.nan
    if not math.isfinite(result):
        raise ValueError(f"请输入有效的{label}。")
    return result


def clip_range(item, settings):
    start = number(settings.get("start", 0), "开始时间")
    end = number(settings.get("end", item["duration"]), "结束时间")
    if not 0 <= start < end or (item["duration"] and end > item["duration"] + 0.001):
        raise ValueError("结束时间须晚于开始时间，且位于文件时长以内。")
    return start, end - start


@dataclass
class Export:
    extension: str
    duration: float
    description: str = ""
    seek: list = field(default_factory=list)
    video: list = field(default_factory=list)
    audio: list = field(default_factory=list)
    two_pass: bool = False

    def commands(self, source, output, workdir):
        base = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                "-progress", "pipe:1", "-nostats", *self.seek, *input_args(source)]
        options = self.video.copy()
        if self.seek:
            options += ["-t", str(self.duration)]
        if self.two_pass:
            # The null muxer and MP4 must feed x264 exactly the same frames, including VFR input.
            options += ["-fps_mode:v", "passthrough", "-passlogfile", str(workdir / "video")]
            yield [*base, *options, "-pass", "1", "-an", "-f", "null", os.devnull]
            options += ["-pass", "2"]
        options += self.audio
        if self.extension in {"mp4", "m4a"}:
            options += ["-movflags", "+faststart"]
        yield [*base, *options, str(output)]


def h264(height=None):
    limit = f"min(ih,{height})" if height else "ih"
    return ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-vf",
            f"scale=-2:'max(2,trunc({limit}/2)*2)'"]


MP4_VIDEO = {"h264", "hevc", "av1", "vp9", "mpeg4", "mpeg2video", "mjpeg"}
MP4_AUDIO = {"aac", "mp3", "alac", "ac3", "eac3", "opus", "flac"}
MKV_VIDEO = MP4_VIDEO | {"vp8", "theora", "mpeg1video", "ffv1", "prores", "huffyuv", "vc1"}
MKV_AUDIO = MP4_AUDIO | {"vorbis", "dts", "truehd", "mp2", "wavpack", "tta"}
PCM_WAV = {"pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_f64le", "pcm_u8"}
AUDIO_FORMATS = {"mp3": ("mp3", "libmp3lame"), "wav": ("pcm_s16le", "pcm_s16le"),
                 "m4a": ("aac", "aac"), "flac": ("flac", "flac")}
COPY_EXTENSIONS = {"aac": "m4a", "alac": "m4a", "mp3": "mp3", "flac": "flac",
                   "opus": "opus", "vorbis": "ogg", "ac3": "ac3", "eac3": "eac3"}


def audio_export(item, fmt, index):
    streams = item["audio"]
    if not streams:
        raise ValueError("文件没有音轨。")
    if index is None:
        track = max(streams, key=lambda s: s["disposition"].get("default", 0))
    else:
        track = next((s for s in streams if s["index"] == index), None)
        if not track:
            raise ValueError("所选音轨不存在。")
    codec = track["codec_name"]
    if fmt == "copy":
        ext = "wav" if codec in PCM_WAV else COPY_EXTENSIONS.get(codec, "mka")
        encoder = "copy"
    else:
        if fmt not in AUDIO_FORMATS:
            raise ValueError("请选择支持的音频格式。")
        ext = fmt
        target, encoder = AUDIO_FORMATS[fmt]
        if codec == target or (fmt == "wav" and codec in PCM_WAV):
            encoder = "copy"
    args = ["-map", f"0:{track['index']}", "-c:a", encoder]
    if encoder == "libmp3lame":
        args += ["-q:a", "2"]
        if track.get("channels", 0) > 2:
            args += ["-ac", "2"]
    if encoder == "aac":
        args += ["-b:a", "160k"]
    return Export(ext, item["duration"], "音轨直接复制" if encoder == "copy" else "音频转码", audio=args)


def plan_export(item, options, settings):
    mode = options["mode"]
    fmt = options.get("format", "mp4")
    if mode == "extract" or (mode == "convert" and fmt in AUDIO_FORMATS):
        return audio_export(item, fmt, settings.get("track") if mode == "extract" else None)
    if mode not in {"convert", "compress", "clip"}:
        raise ValueError("请选择处理方式。")
    video, audio = item["video"], item["audio"]
    if not video and mode != "clip":
        raise ValueError("文件没有视频画面，请选择音频输出格式。")
    ext = fmt if mode == "convert" else "mp4"
    if ext not in {"mp4", "mkv"}:
        raise ValueError("请选择支持的视频格式。")
    plan = Export(ext, item["duration"])
    if video:
        plan.video = ["-map", f"0:{video['index']}"]
    if mode == "clip":
        start, plan.duration = clip_range(item, settings)
        plan.seek = ["-ss", str(start)]
        if options.get("cut") == "fast":
            plan.extension = "mkv" if video else "mka"
            plan.video += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
            plan.audio = ["-map", "0:a?"]
            plan.description = "按关键帧复制"
            return plan
        plan.extension = "mp4" if video else "m4a"
    compatible_video = MP4_VIDEO if ext == "mp4" else MKV_VIDEO
    video_copy = mode == "convert" and video["codec_name"] in compatible_video
    height = None
    if mode == "compress":
        height = options.get("height", 1080)
        if height not in {0, 480, 720, 1080, 2160}:
            raise ValueError("请选择支持的输出高度。")
    if video:
        plan.video += ["-c:v", "copy"] if video_copy else h264(height)
        if video_copy and ext == "mp4" and video["codec_name"] == "hevc":
            plan.video += ["-tag:v", "hvc1"]
    if mode == "compress" and options.get("size") is not None:
        size = number(options["size"], "目标大小")
        if size <= 0 or plan.duration <= 0:
            raise ValueError("按大小压缩需要有效的目标大小和文件时长。")
        # Reserve container overhead and a fixed AAC budget for each retained track.
        rate = int(size * 1_000_000 * 8 * 0.96 / plan.duration / 1000) - 128 * len(audio)
        if rate < 64:
            raise ValueError("目标大小过小，请增大目标或缩短视频。")
        plan.two_pass = True
        plan.video += ["-b:v", f"{rate}k"]
    elif video and not video_copy:
        plan.video += ["-crf", "24" if mode == "compress" else "19"]
    compatible_audio = MP4_AUDIO if ext == "mp4" else MKV_AUDIO | PCM_WAV
    copied_audio = 0
    for n, track in enumerate(audio):
        copy = mode == "convert" and track["codec_name"] in compatible_audio
        plan.audio += ["-map", f"0:{track['index']}", f"-c:a:{n}", "copy" if copy else "aac"]
        if copy:
            copied_audio += 1
        else:
            plan.audio += [f"-b:a:{n}", "128k" if mode == "compress" else "160k"]
    parts = []
    if video:
        parts.append("视频直接复制" if video_copy else "视频转码")
    if audio:
        parts.append(f"{copied_audio}/{len(audio)} 条音轨直接复制" if mode == "convert" else "音频转码")
    plan.description = " · ".join(parts)
    return plan
