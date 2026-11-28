"""Audio capture, decoding and Whisper inference in a short-lived worker process."""

import os
import re
import subprocess
import time
import wave
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryFile

RATE = 16_000
VAD_MODEL = Path(__file__).parent / "assets" / "silero-vad" / "ggml-silero-v6.2.0.bin"
SOUND_CUE = re.compile(
    r"[\[(【（]\s*(?:music(?:\s+playing)?|background music|instrumental music|applause|"
    r"laughter|silence|blank_audio|no speech|背景音[乐樂]|音[乐樂]|掌[声聲]|笑[声聲]|[♪♫♬\s]+)\s*[\])】）]",
    re.IGNORECASE,
)


def record_audio(target, finish, report):
    import sounddevice as sd

    try:
        rate = int(sd.query_devices(kind="input")["default_samplerate"])
        with sd.RawInputStream(samplerate=rate, channels=1, dtype="int16") as microphone:
            with wave.open(target, "wb") as wav:
                wav.setparams((1, 2, rate, 0, "NONE", ""))
                frames = 0
                report(stage="recording", seconds=0)
                while not finish.is_set():
                    data, overflow = microphone.read(max(1, rate // 10))
                    if overflow:
                        raise ValueError("录音设备丢失了部分音频，请关闭占用麦克风的应用后重试。")
                    wav.writeframesraw(data)
                    previous = frames // rate
                    frames += len(data) // 2
                    if frames // rate != previous:
                        report(seconds=frames // rate)
    except sd.PortAudioError as exc:
        raise ValueError("无法使用默认麦克风。请检查系统的输入设备和麦克风权限。") from exc
    if not frames:
        raise ValueError("没有录到音频，请重新录音。")
    target.seek(0)


def audio_blocks(source, executable):
    import numpy as np

    # fd: keeps the input seekable, including MP4s with their index at the end.
    # FFmpeg writes each packet's sample offset and size before flushing its PCM.
    args = [executable, "-nostdin", "-v", "error", "-copyts", "-start_at_zero",
            "-protocol_whitelist", "fd", "-i", "fd:", "-vn", "-sn", "-dn",
            "-ac", "1", "-ar", str(RATE), "-c:a", "pcm_f32le", "-enc_time_base", f"1:{RATE}",
            "-stats_mux_pre", "pipe:2", "-stats_mux_pre_fmt", "PCM {pts} {size}",
            "-flush_packets", "1", "-f", "f32le", "pipe:1"]
    with subprocess.Popen(args, stdin=source, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as decoder:
        position = 0
        error = ""
        try:
            for line in decoder.stderr:
                fields = line.split()
                if len(fields) != 3 or fields[0] != b"PCM":
                    error = (error + line.decode("utf-8", "replace"))[-2000:]
                    continue
                size = int(fields[2])
                data = decoder.stdout.read(size)
                if len(data) != size or size % 4:
                    raise ValueError("音频解码中断。")
                if fields[1].lstrip(b"-").isdigit():
                    position = int(fields[1])
                samples = np.frombuffer(data, dtype="<f4")
                if position + len(samples) > 0:
                    yield max(0, position), samples[max(0, -position):]
                position += len(samples)
            if decoder.wait():
                if "does not contain any stream" in error:
                    raise ValueError("文件中没有音轨，请选择包含声音的文件。")
                raise ValueError("无法解码音频，请检查文件是否完整或换一种格式。")
        finally:
            if decoder.poll() is None:
                decoder.kill()


def audio_chunks(blocks, seconds=300):
    """Bound inference memory and split long continuous audio near a quiet boundary."""
    import numpy as np

    limit = seconds * RATE
    start = 0
    buffer = bytearray()
    for position, block in blocks:
        length = len(buffer) // 4
        # Container time bases can round adjacent frame positions by a millisecond.
        if buffer and abs(position - start - length) > RATE // 20:
            yield start, np.frombuffer(buffer, dtype=np.float32)
            buffer = bytearray()
        if not buffer:
            start = position
        buffer.extend(block.tobytes())
        while len(buffer) >= limit * 4:
            samples = np.frombuffer(buffer, dtype=np.float32)
            step = RATE // 10
            tail = samples[limit - 2 * RATE:limit].reshape(-1, step)
            cut = limit - 2 * RATE + int(np.argmin(np.mean(tail * tail, axis=1))) * step + step // 2
            yield start, samples[:cut]
            buffer = buffer[cut * 4:]
            start += cut
    if buffer:
        yield start, np.frombuffer(buffer, dtype=np.float32)


def transcribe(source, path, language, report, executable, abort):
    from _pywhispercpp import whisper_vad_default_params
    import numpy as np
    from pywhispercpp.model import Model

    if not path.is_file():
        raise ValueError("语音模型文件已被移除，请重新打开工具箱并下载模型。")
    report(stage="decoding")
    recognizer = None
    with closing(audio_blocks(source, executable)) as blocks:
        has_audio = False
        for offset, samples in audio_chunks(blocks):
            has_audio = True
            if not np.any(samples):
                continue
            if recognizer is None:
                report(stage="loading")
                if not VAD_MODEL.is_file():
                    raise ValueError("缺少人声检测组件，请重新安装桌面工具箱。")
                vad_params = whisper_vad_default_params()
                # Keep the onset of a word when speech starts after music or silence.
                vad_params.speech_pad_ms = 250
                recognizer = Model(
                    str(path), n_threads=min(6, os.cpu_count() or 1),
                    language="" if language == "auto" else language,
                    translate=False, print_progress=False, print_realtime=False,
                    vad=True, vad_model_path=str(VAD_MODEL), vad_params=vad_params,
                    context_params={"use_gpu": False},
                )
                report(stage="transcribing")
            start_ms = round(offset * 1000 / RATE)
            duration_ms = round(len(samples) * 1000 / RATE)

            def on_segment(segment):
                text = " ".join(SOUND_CUE.sub(" ", segment.text).split())
                begin = min(duration_ms, max(0, segment.t0 * 10))
                end = min(duration_ms, max(begin + 1, segment.t1 * 10))
                if text.strip("♪♫♬ ") and end > begin:
                    report(segment={"start": start_ms + begin, "end": start_ms + end, "text": text})

            if len(samples) < RATE:
                samples = np.pad(samples, (0, RATE - len(samples)))
            recognizer.transcribe(samples, new_segment_callback=on_segment, abort_callback=abort.is_set)
        if not has_audio:
            raise ValueError("音轨为空，请选择其他文件。")


def speech_worker(sender, finish, model_path, media_path, language, executable, abort, url=None, directory=None):
    def report(**event):
        sender.send(event)

    try:
        # Let the parent stop a stalled decoder or downloader together with this worker.
        if os.name != "nt":
            os.setsid()
        if url:
            from .video_link import download_audio

            media_path = download_audio(url, directory, executable, report, abort)
        with ExitStack() as stack:
            if media_path is None:
                source = stack.enter_context(TemporaryFile())
                record_audio(source, finish, report)
            else:
                source = stack.enter_context(media_path.open("rb"))
            begin = time.monotonic()
            transcribe(source, model_path, language, report, executable, abort)
            report(stage="done", elapsed=round(time.monotonic() - begin, 1))
    except Exception as exc:
        report(stage="error", error=str(exc))
    finally:
        sender.close()
