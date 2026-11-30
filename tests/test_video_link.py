import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from desktop_toolbox.speech import SpeechTool
from desktop_toolbox.video_link import download_audio, shared_url


class VideoLinkTests(unittest.TestCase):
    def test_shared_text_preserves_query_and_balanced_parentheses(self):
        link = "https://example.com/(talk)?p=2&t=10"
        self.assertEqual(shared_url(f"【访谈】（{link}）。\n复制分享"), link)
        self.assertEqual(shared_url(f"({link})\n{link}"), link)
        for invalid in ("普通文本", "file:///example.wav", "https://", link + " https://other.test/"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                shared_url(invalid)

    def test_douyin_web_pages_with_a_video_id_resolve_to_the_video_url(self):
        video_id = "6961737553342991651"
        video = f"https://www.douyin.com/video/{video_id}"
        for path in ("/", "/search/example", "/jingxuan", "/user/profile"):
            page = f"https://www.douyin.com{path}?track=1&modal_id={video_id}"
            with self.subTest(path=path):
                self.assertEqual(shared_url(f"抖音分享 {page}"), video)
                self.assertEqual(shared_url(f"{page}\n{video}"), video)
        for url in (f"https://example.com/search?modal_id={video_id}", "https://www.douyin.com/?modal_id=text"):
            with self.subTest(url=url):
                self.assertEqual(shared_url(url), url)

    def test_playlists_and_live_streams_never_start_a_download(self):
        with patch("yt_dlp.YoutubeDL") as ydl:
            downloader = ydl.return_value.__enter__.return_value
            for info in ({"_type": "playlist"}, {"is_live": True}, {"live_status": "is_upcoming"}):
                downloader.extract_info.return_value = info
                with self.subTest(info=info), self.assertRaises(ValueError):
                    download_audio("https://example.com/watch", ".", "ffmpeg", Mock(), threading.Event())
            downloader.process_info.assert_not_called()

    def test_cancel_stalled_download_cleans_temporary_files(self):
        downloading = threading.Event()
        release = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(1024 * 1024))
                self.end_headers()
                self.wfile.write(bytes(32768))
                if self.headers.get("Range") or speech.status()["stage"] == "fetching":
                    downloading.set()
                release.wait(12)

            def log_message(self, *args):
                pass

        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            speech = SpeechTool(folder, None, Mock())
            speech._engine.executable.return_value = folder / "ffmpeg"
            speech._update(ready=True)
            with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    with patch("desktop_toolbox.speech.TemporaryDirectory",
                               side_effect=lambda **kw: tempfile.TemporaryDirectory(dir=folder, **kw)):
                        speech.import_link(f"http://127.0.0.1:{server.server_port}/sample.wav", "zh")
                        self.assertTrue(downloading.wait(10), speech.status())
                        with self.assertRaisesRegex(ValueError, "正在运行"):
                            speech.import_link("https://example.com/other", "en")
                        speech._close()
                    self.assertEqual(speech.status()["stage"], "cancelled")
                    self.assertEqual(list(folder.iterdir()), [])
                finally:
                    release.set()
                    speech._close()
                    server.shutdown()
