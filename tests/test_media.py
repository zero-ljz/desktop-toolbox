import base64
import gzip
import hashlib
import os
import platform
import subprocess
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from desktop_toolbox import model
from desktop_toolbox.media import MediaTool
from desktop_toolbox.media_ffmpeg import inspect_media
from desktop_toolbox.media_runtime import ASSETS, FFmpegRuntime
from desktop_toolbox.speech import SpeechTool
from desktop_toolbox.transcription import RATE, audio_blocks, audio_chunks


def wait_for_engine(engine, name=None):
    timeout = time.monotonic() + 10
    while engine.status(name)["stage"] in {"checking", "connecting", "downloading", "verifying"}:
        if time.monotonic() > timeout:
            raise TimeoutError("等待本地组件超时")
        time.sleep(0.01)
    return engine.status(name)


class RuntimeTests(unittest.TestCase):
    def test_explicit_download_integrity_and_offline_restart(self):
        target = {"win32": "win32-x64", "darwin": "darwin-arm64", "linux": "linux-x64"}[sys.platform]
        if sys.platform == "linux" and platform.machine() == "aarch64":
            target = "linux-arm64"
        raw = b"local test runtime"
        compressed = gzip.compress(raw)
        specs = [(name, len(compressed), hashlib.sha256(compressed).hexdigest(),
                  len(raw), hashlib.sha256(raw).hexdigest()) for name in ["ffmpeg", "ffprobe"]]
        with tempfile.TemporaryDirectory() as temp, patch.dict(ASSETS, {target: specs}):
            root = Path(temp)
            engine = FFmpegRuntime(root)
            self.assertFalse(engine.status()["ready"])
            self.assertFalse(list(root.iterdir()))
            with patch("desktop_toolbox.model.fetch", side_effect=lambda part, *_: part.write_bytes(b"bad")):
                engine.download()
                self.assertEqual(wait_for_engine(engine)["stage"], "error")
                self.assertFalse(list(root.rglob("*.part")))
            def fetch(part, *args):
                part.write_bytes(compressed)

            with patch("desktop_toolbox.model.fetch", side_effect=fetch) as downloads:
                engine.download("ffmpeg")
                self.assertTrue(wait_for_engine(engine, "ffmpeg")["ready"])
                self.assertFalse(engine.status()["ready"])
                self.assertFalse(list(root.rglob("ffprobe*")))
                downloads.reset_mock()
                engine.download()
                self.assertTrue(wait_for_engine(engine)["ready"])
                downloads.assert_called_once()
                self.assertTrue(downloads.call_args.args[0].name.startswith("ffprobe"))
            with patch("desktop_toolbox.model.fetch", side_effect=AssertionError):
                offline = FFmpegRuntime(root)
                self.assertTrue(wait_for_engine(offline)["ready"])
                self.assertEqual(offline.executable("ffmpeg").read_bytes(), raw)
                offline.executable("ffprobe").write_bytes(b"x" * len(raw))
                self.assertEqual(wait_for_engine(FFmpegRuntime(root))["stage"], "error")


class MediaExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app_data = Path(os.environ.get("LOCALAPPDATA", Path.home() / "Library/Application Support"))
        cls.engine_dir = Path(os.environ.get("TOOLBOX_TEST_FFMPEG_DIR", app_data / "desktop-toolbox" / "ffmpeg"))
        engine = FFmpegRuntime(cls.engine_dir)
        if not wait_for_engine(engine)["ready"]:
            raise unittest.SkipTest("媒体导出集成测试需要已下载的 FFmpeg 组件")
        cls.ffmpeg = engine.executable("ffmpeg")
        cls.media_dir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.media_dir.cleanup)
        cls.source = Path(cls.media_dir.name) / "双音轨 sample.mkv"
        subprocess.run([cls.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=320x240:rate=25", "-f", "lavfi", "-i", "sine=frequency=330",
                        "-f", "lavfi", "-i", "sine=frequency=660", "-t", "4", "-map", "0:v",
                        "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-g", "25",
                        "-c:a:0", "aac", "-c:a:1", "pcm_s24le", cls.source], check=True)

    def setUp(self):
        output = tempfile.TemporaryDirectory()
        self.addCleanup(output.cleanup)
        self.folder = Path(output.name)
        self.tool = MediaTool(FFmpegRuntime(self.engine_dir), lambda *args, **kwargs: [self.source])
        self.assertTrue(wait_for_engine(self.tool._engine)["ready"])
        self.addCleanup(self.tool._close)
        self.tool.choose_files()
        self.tool._folder = self.folder
        self.key = self.tool.status()["items"][0]["id"]

    def finish(self):
        timeout = time.monotonic() + 15
        while self.tool.status()["running"]:
            self.assertLess(time.monotonic(), timeout)
            time.sleep(0.02)
        return self.tool.status()["items"][0]

    def export(self, options, **settings):
        self.tool.start(options, {self.key: settings})
        row = self.finish()
        self.assertEqual(row["state"], "done", row["detail"])
        self.assertEqual(row["progress"], 100)
        output = Path(row["output"])
        return output, inspect_media(output, self.tool._capture)

    def test_partial_transcode_and_duplicate_output(self):
        opts = {"mode": "convert", "format": "mp4"}
        first, info = self.export(opts)
        self.assertEqual([a["codec_name"] for a in info["audio"]], ["aac", "aac"])
        for stream in ["v:0", "a:0"]:
            def stream_hash(path):
                return subprocess.check_output([self.ffmpeg, "-v", "error", "-i", path,
                                                "-map", "0:" + stream, "-c", "copy", "-f", "hash", "-"])
            self.assertEqual(stream_hash(self.source), stream_hash(first))
        second, _ = self.export(opts)
        self.assertNotEqual(first, second)
        self.assertTrue(first.is_file())

    def test_uploaded_media_is_seekable_during_probe_preview_and_export(self):
        self.tool.remove(self.key)
        self.tool.import_files([self.source], uploaded=True)
        row, = self.tool.status()["items"]
        self.key = row["id"]
        self.assertAlmostEqual(row["duration"], 4, delta=0.1)
        preview = self.tool._preview_bytes(self.key, {"start": 1.0, "end": 2.0})
        self.assertEqual(preview[4:8], b"ftyp")
        path, _ = self.export({"mode": "compress", "size": 0.2, "height": 480})
        task_id = self.tool.status()["taskId"]
        source, name, size = self.tool._output_source(self.key, task_id)
        with source:
            self.assertEqual((name, size), (path.name, path.stat().st_size))
            self.assertEqual(source.read(), path.read_bytes())

    def test_selected_track_and_audio_only_clip(self):
        output, info = self.export({"mode": "extract", "format": "copy"}, track=2)
        self.assertEqual(output.suffix, ".wav")
        self.assertEqual(info["audio"][0]["codec_name"], "pcm_s24le")
        self.tool.remove(self.key)
        self.tool._add_files([output])
        self.key = self.tool.status()["items"][0]["id"]
        _, info = self.export({"mode": "clip"}, start=0.5, end=1.5)
        self.assertIsNone(info["video"])
        self.assertAlmostEqual(info["duration"], 1, delta=0.05)

    def test_speech_decoder_keeps_video_offsets_and_handles_recording_files(self):
        delayed = self.folder / "延迟音轨.mp4"
        subprocess.run([self.ffmpeg, "-v", "error", "-i", self.source, "-itsoffset", "2",
                        "-i", self.source, "-map", "0:v", "-map", "1:a:0", "-c", "copy",
                        "-t", "3", delayed], check=True)
        with delayed.open("rb") as source:
            chunks = list(audio_chunks(audio_blocks(source, self.ffmpeg)))
        self.assertEqual(len(chunks), 1)
        self.assertAlmostEqual(chunks[0][0] / RATE, 2, delta=0.06)
        self.assertAlmostEqual(len(chunks[0][1]) / RATE, 1, delta=0.06)
        # Microphone recordings are seekable temporary WAVs passed to FFmpeg on stdin.
        with tempfile.TemporaryFile() as recording:
            with wave.open(recording, "wb") as wav:
                wav.setparams((1, 2, 48000, 0, "NONE", ""))
                wav.writeframes(bytes(48000 * 2))
            recording.seek(0)
            chunks = list(audio_chunks(audio_blocks(recording, self.ffmpeg)))
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0][0], 0)
        self.assertEqual(len(chunks[0][1]), RATE)

    def test_silent_file_releases_speech_worker_for_immediate_retry(self):
        speech = SpeechTool(self.folder, None, self.tool._engine)
        # A silent track exercises the real spawned decoder without loading Whisper.
        (self.folder / model.WHISPER.filename).touch()
        speech._update(ready=True)
        path = self.folder / "silence.wav"
        with wave.open(str(path), "wb") as wav:
            wav.setparams((1, 2, RATE, 0, "NONE", ""))
            wav.writeframes(bytes(RATE * 2))
        for session in (1, 2):
            speech.import_files([path], "auto")
            deadline = time.monotonic() + 10
            while (state := speech.status())["stage"] not in ("done", "error"):
                self.assertLess(time.monotonic(), deadline, state)
                time.sleep(0.02)
            self.assertEqual((state["stage"], state["session"], state["segments"]), ("done", session, []))
            self.assertIsNone(speech._worker)

    def test_two_pass_and_clip_modes(self):
        output, info = self.export({"mode": "compress", "size": 0.2, "height": 480})
        self.assertEqual(info["video"]["height"], 240)
        self.assertEqual(len(info["audio"]), 2)
        self.assertLess(output.stat().st_size, 210_000)
        for cut in ["exact", "fast"]:
            _, info = self.export({"mode": "clip", "cut": cut}, start=1.56, end=2.76)
            self.assertAlmostEqual(info["duration"], 1.2, delta=0.055 if cut == "exact" else 1.1)
        preview = self.tool.preview(self.key, {"start": 1.56, "end": 2.76})
        data = base64.b64decode(preview.split(",", 1)[1], validate=True)
        self.assertEqual(data[4:8], b"ftyp")

    def test_failure_and_cancel_cleanup(self):
        self.tool._add_files([self.source])
        self.assertEqual(len(self.tool.status()["items"]), 1)
        self.tool.start({"mode": "clip"}, {self.key: {"start": 3, "end": 1}})
        self.assertEqual(self.finish()["state"], "failed")
        self.tool.start({"mode": "compress"}, {})
        self.tool.cancel()
        self.assertEqual(self.finish()["state"], "cancelled")
        self.assertFalse(list(self.folder.iterdir()))
