"""Audio capture, decoding and Whisper inference in a short-lived worker process."""

import os
import time
import wave
from contextlib import ExitStack
from tempfile import TemporaryFile

RATE = 16_000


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
        raise ValueError("无法使用默认麦克风。请检查 Windows 输入设备和桌面应用麦克风权限。") from exc
    if not frames:
        raise ValueError("没有录到音频，请重新录音。")
    target.seek(0)


def audio_blocks(source):
    import av

    # Keep timestamps relative to the media timeline (including delayed video audio).
    with av.open(source, options={"protocol_whitelist": ""}) as container:
        stream = container.streams.best("audio")
        if stream is None:
            raise ValueError("文件中没有音轨，请选择包含声音的文件。")
        origin = (container.start_time or 0) / av.time_base
        resampler = av.AudioResampler(format="flt", layout="mono", rate=RATE)
        position = 0

        def frames():
            for decoded in container.decode(stream):
                yield from resampler.resample(decoded)
            yield from resampler.resample(None)

        for frame in frames():
            if frame.pts is not None:
                position = round((float(frame.pts * frame.time_base) - origin) * RATE)
            samples = frame.to_ndarray().reshape(-1)
            if position + len(samples) > 0:
                yield max(0, position), samples[max(0, -position):]
            position += len(samples)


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


def transcribe(source, path, language, report):
    import av
    import numpy as np
    from pywhispercpp.model import Model

    if not path.is_file():
        raise ValueError("语音模型文件已被移除，请重新打开工具箱并下载模型。")
    report(stage="decoding")
    recognizer = None
    try:
        has_audio = False
        for offset, samples in audio_chunks(audio_blocks(source)):
            has_audio = True
            if not np.any(samples):
                continue
            if recognizer is None:
                report(stage="loading")
                recognizer = Model(
                    str(path), n_threads=min(6, os.cpu_count() or 1),
                    language="" if language == "auto" else language,
                    translate=False, print_progress=False, print_realtime=False,
                    context_params={"use_gpu": False},
                )
                report(stage="transcribing")
            start_ms = round(offset * 1000 / RATE)
            duration_ms = round(len(samples) * 1000 / RATE)

            def on_segment(segment):
                text = segment.text.strip()
                begin = min(duration_ms, max(0, segment.t0 * 10))
                end = min(duration_ms, max(begin + 1, segment.t1 * 10))
                if text and end > begin:
                    report(segment={"start": start_ms + begin, "end": start_ms + end, "text": text})

            if len(samples) < RATE:
                samples = np.pad(samples, (0, RATE - len(samples)))
            recognizer.transcribe(samples, new_segment_callback=on_segment)
        if not has_audio:
            raise ValueError("音轨为空，请选择其他文件。")
    except av.FFmpegError as exc:
        raise ValueError("无法解码音频，请检查文件是否完整或换一种格式。") from exc


def speech_worker(sender, finish, model_path, media_path, language):
    def report(**event):
        sender.send(event)

    try:
        with ExitStack() as stack:
            if media_path is None:
                source = stack.enter_context(TemporaryFile())
                record_audio(source, finish, report)
            else:
                source = stack.enter_context(media_path.open("rb"))
            begin = time.monotonic()
            transcribe(source, model_path, language, report)
            report(stage="done", elapsed=round(time.monotonic() - begin, 1))
    except Exception as exc:
        report(stage="error", error=str(exc))
    finally:
        sender.close()
