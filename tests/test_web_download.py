import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock

from desktop_toolbox.douyin_browser import _read_detail
from desktop_toolbox.media_runtime import FFmpegRuntime
from desktop_toolbox.web_download import TERMINAL, WebDownloadTool


class DouyinBrowserTests(unittest.TestCase):
    def test_reads_only_details_for_the_requested_video(self):
        socket = Mock()
        detail_url = "https://www.douyin.com/aweme/v1/web/aweme/detail/"

        def response(request_id, url):
            return {"method": "Network.responseReceived",
                    "params": {"requestId": request_id, "response": {"status": 200, "url": url}}}

        def finished(request_id):
            return {"method": "Network.loadingFinished", "params": {"requestId": request_id}}

        def result(command_id, video_id):
            return {"id": command_id, "result": {"body": json.dumps({
                "aweme_detail": {"aweme_id": video_id, "video": {"width": 720}},
            })}}

        socket.recv.side_effect = [json.dumps(message) for message in [
            response("foreign", detail_url.replace("www.douyin.com", "example.test")), finished("foreign"),
            response("other", detail_url), finished("other"), result(3, "2"),
            response("requested", detail_url), finished("requested"), result(4, "1"),
        ]]
        detail = _read_detail(socket, "https://www.douyin.com/video/1", "1", threading.Event())
        self.assertEqual(detail["aweme_id"], "1")
        commands = [json.loads(call.args[0]) for call in socket.send.call_args_list]
        self.assertEqual([command["params"]["requestId"] for command in commands
                          if command["method"] == "Network.getResponseBody"], ["other", "requested"])


class WebDownloadTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        engine = Mock()
        engine.executable.return_value = root / "ffmpeg"
        engine.status.return_value = {"ready": True}
        self.tool = WebDownloadTool(root, engine, None)
        self.tool._folder = root / "downloads"
        data = io.BytesIO()
        with wave.open(data, "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", ""))
            wav.writeframes(b"\0" * 16000)
        payload = data.getvalue()
        self.missing = True
        self.video = b""
        self.stalled = threading.Event()
        release = threading.Event()
        case = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/feed":
                    base = f"http://127.0.0.1:{self.server.server_port}"
                    items = "".join(f'<item><title>{name}</title><enclosure url="{base}/{name}.wav" /></item>'
                                    for name in ("first", "second"))
                    self.send_payload(f"<rss version='2.0'><channel><title>Feed</title>{items}</channel></rss>".encode(),
                                      "application/rss+xml")
                elif self.path == "/stalled.wav":
                    case.stalled.set()
                    release.wait(12)
                elif self.path == "/second.wav" and case.missing:
                    self.send_error(404)
                elif self.path == "/private.wav" and self.headers.get("Cookie") != "access=fixture":
                    self.send_error(403)
                elif self.path == "/movie.webm":
                    self.send_payload(case.video, "video/webm")
                else:
                    self.send_payload(payload, "audio/wav")

            def send_payload(self, content, mime):
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def log_message(self, *args):
                pass

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        self.url = f"http://127.0.0.1:{server.server_port}"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.addCleanup(release.set)
        self.addCleanup(self.tool._close)

    def wait_for_jobs(self):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            jobs = self.tool.status()["jobs"]
            if jobs and all(job["stage"] in TERMINAL for job in jobs):
                return jobs
            time.sleep(0.05)
        self.fail(self.tool.status())

    def test_partial_playlist_retry_preserves_completed_items_and_existing_files(self):
        self.tool.enqueue("播客分享 " + self.url + "/feed", "audio", "original", 0, True)
        first, = self.wait_for_jobs()
        self.assertEqual(first["stage"], "partial", first)
        saved, = first["files"]
        self.missing = False
        self.tool.retry(first["id"])
        done, = self.wait_for_jobs()
        self.assertEqual(done["stage"], "done", done)
        self.assertEqual(len(done["files"]), 2)
        self.assertEqual(done["files"][0], saved)

        # With the playlist option disabled, process one item and keep the previous files.
        self.tool.enqueue(self.url + "/feed", "audio", "original", 0, False)
        _, duplicate = self.wait_for_jobs()
        self.assertEqual(duplicate["stage"], "done", duplicate)
        copy, = duplicate["files"]
        self.assertIn("(1)", copy["name"])
        source, name, _ = self.tool._output_source(copy["id"])
        with source:
            self.assertEqual(source.read(4), b"RIFF")
        self.assertEqual(name, copy["name"])
        self.tool.clear_finished()
        self.assertEqual(self.tool.status()["jobs"], [])
        self.assertEqual(len(list(self.tool._folder.iterdir())), 3)

    def test_cancel_stalled_link_then_continue_queue(self):
        self.tool.enqueue(f"{self.url}/stalled.wav\n{self.url}/sample.wav", "audio", "original", 0, False)
        self.assertTrue(self.stalled.wait(15), self.tool.status())
        self.tool.cancel(self.tool.status()["jobs"][0]["id"])
        cancelled, done = self.wait_for_jobs()
        self.assertEqual(cancelled["stage"], "cancelled")
        self.assertEqual(done["stage"], "done", done)
        self.assertEqual([path.name for path in self.tool._folder.iterdir()], [done["files"][0]["name"]])

    def test_extract_audio_from_direct_video_with_unknown_codecs(self):
        default_data = Path.home() / ("Library/Application Support" if sys.platform == "darwin" else ".local/share")
        app_data = Path(os.environ.get("LOCALAPPDATA", default_data))
        engine_dir = Path(os.environ.get("TOOLBOX_TEST_FFMPEG_DIR", app_data / "desktop-toolbox/ffmpeg"))
        engine = FFmpegRuntime(engine_dir)
        deadline = time.monotonic() + 10
        while engine.status()["stage"] == "checking" and time.monotonic() < deadline:
            time.sleep(0.05)
        if not engine.status()["ready"]:
            self.skipTest("FFmpeg is not installed")
        ffmpeg = engine.executable("ffmpeg")
        source = self.tool._folder.parent / "movie.webm"
        subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:d=0.2",
                        "-f", "lavfi", "-i", "sine=d=0.2", "-c:v", "libvpx-vp9", "-c:a", "libopus",
                        source], check=True)
        self.video = source.read_bytes()
        self.tool._engine = engine
        self.tool.enqueue(self.url + "/movie.webm", "audio", "mp3", 0, False)
        done, = self.wait_for_jobs()
        self.assertEqual(done["stage"], "done", done)
        self.assertTrue(done["files"][0]["name"].endswith(".mp3"))

    def test_cookie_file_is_used_in_memory_and_results_stay_in_desktop_queue(self):
        cookies = self.tool._folder.parent / "cookies.txt"
        content = "# Netscape HTTP Cookie File\n127.0.0.1\tFALSE\t/\tFALSE\t0\taccess\tfixture\n"
        cookies.write_text(content, encoding="utf-8")
        self.tool.enqueue_authenticated(self.url + "/private.wav", "audio", "original", 0, False, cookies)
        done, = self.wait_for_jobs()
        self.assertEqual(done["stage"], "done", done)
        self.assertEqual(cookies.read_text(encoding="utf-8"), content)
        self.assertEqual(self.tool.status(browser=True)["jobs"], [])
        with self.assertRaises(KeyError):
            self.tool._output_source(done["files"][0]["id"], browser=True)
        self.tool.clear_finished(browser=True)
        self.assertEqual(len(self.tool.status()["jobs"]), 1)

    def test_retry_can_apply_new_cookies_to_an_existing_download(self):
        self.tool.enqueue(self.url + "/private.wav", "audio", "original", 0, False)
        failure, = self.wait_for_jobs()
        self.assertEqual(failure["stage"], "failed", failure)

        cookies = self.tool._folder.parent / "retry-cookies.txt"
        cookies.write_text("# Netscape HTTP Cookie File\n127.0.0.1\tFALSE\t/\tFALSE\t0\taccess\tfixture\n",
                           encoding="utf-8")
        self.tool.retry_authenticated(failure["id"], cookies)
        done, = self.wait_for_jobs()
        self.assertEqual(done["id"], failure["id"])
        self.assertEqual(done["stage"], "done", done)
        self.assertEqual(self.tool.status(browser=True)["jobs"], [])
