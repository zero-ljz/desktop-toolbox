import hashlib
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

from desktop_toolbox.file_downloader import FileDownloader, link_entries


ARIA2 = os.environ.get("TOOLBOX_TEST_ARIA2") or shutil.which("aria2c")
PAYLOAD = bytes(range(256)) * 12288


def bencode(value):
    if isinstance(value, int):
        return f"i{value}e".encode()
    if isinstance(value, bytes):
        return str(len(value)).encode() + b":" + value
    return b"d" + b"".join(bencode(key) + bencode(value[key]) for key in sorted(value)) + b"e"


class Source(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/announce"):
            peers = socket.inet_aton("127.0.0.1") + struct.pack("!H", self.server.seed_port)
            body = bencode({b"interval": 10, b"peers": peers})
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/retry") and not self.server.allow_retry:
            self.send_error(404)
            return
        start, end = 0, len(PAYLOAD) - 1
        header = self.headers.get("Range")
        if header:
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", header)
            start = int(match[1])
            end = min(end, int(match[2] or end))
            self.server.request_offsets.append(start)
        try:
            self.send_response(206 if header else 200)
            if header:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(PAYLOAD)}")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if self.path == "/slow":
                self.send_header("Content-Disposition", 'attachment; filename="archive.bin"')
            self.end_headers()
            for offset in range(start, end + 1, 16384):
                self.wfile.write(PAYLOAD[offset:min(offset + 16384, end + 1)])
                if self.path == "/slow":
                    time.sleep(0.025)
        except ConnectionError:
            pass

    def log_message(self, *args):
        pass


class QueueTests(unittest.TestCase):
    def test_links_are_validated_as_a_batch(self):
        magnet = "magnet:?xt=urn:btih:" + "a" * 40 + "&dn=Example"
        self.assertEqual(link_entries(f"https://example.org/a%20b.zip\n{magnet}\n{magnet}"), [
            ("http", "https://example.org/a%20b.zip", "a b.zip"), ("magnet", magnet, "Example"),
        ])
        with self.assertRaisesRegex(ValueError, "第 2 行"):
            link_entries("https://example.org/file\nfile:///etc/hosts")


@unittest.skipUnless(ARIA2, "Set TOOLBOX_TEST_ARIA2 to run native aria2 integration tests")
class AriaIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.output = self.root / "output"
        self.output.mkdir()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Source)
        self.server.request_offsets = []
        self.server.allow_retry = False
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.tool = self.open_tool()

    def open_tool(self):
        tool = FileDownloader(self.root / "state", lambda *a, **kw: [str(self.output)])
        tool._runtime._system = Path(ARIA2).absolute()
        tool.choose_folder()
        self.addCleanup(tool._close)
        return tool

    def wait_for(self, condition, timeout=20):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            state = self.tool.status()
            if condition(state["jobs"]):
                return state["jobs"]
            if state["error"] or any(job["stage"] == "failed" for job in state["jobs"]):
                self.fail(state)
            time.sleep(0.1)
        self.fail(self.tool.status())

    def test_pause_restart_resume_and_keep_existing_file(self):
        existing = self.output / "archive.bin"
        existing.write_bytes(b"original")
        self.tool.enqueue(self.base + "/slow")
        job, = self.wait_for(lambda jobs: jobs and jobs[0]["received"] > 0)
        self.tool.pause(job["id"])
        self.tool._close()
        self.server.request_offsets.clear()
        self.tool = self.open_tool()
        self.assertEqual(self.tool.status()["jobs"][0]["stage"], "paused")
        self.tool.resume(job["id"])
        job, = self.wait_for(lambda jobs: jobs and jobs[0]["stage"] == "done")
        self.assertTrue(any(self.server.request_offsets))
        self.assertEqual(existing.read_bytes(), b"original")
        self.assertEqual(Path(job["output"]).read_bytes(), PAYLOAD)
        self.tool.clear_completed()
        self.wait_for(lambda jobs: not jobs)
        self.assertEqual(Path(job["output"]).read_bytes(), PAYLOAD)

    def test_failed_download_can_be_retried(self):
        self.tool.enqueue(self.base + "/retry")
        failed, = self.wait_for(lambda jobs: any(job["stage"] == "failed" for job in jobs))
        self.server.allow_retry = True
        self.tool.retry(failed["id"])
        done, = self.wait_for(lambda jobs: any(job["stage"] == "done" for job in jobs))
        self.assertEqual(Path(done["output"]).read_bytes(), PAYLOAD)

    def _torrent(self, name, webseed=False):
        piece_size = 65536
        info = {b"name": name.encode(), b"length": len(PAYLOAD), b"piece length": piece_size,
                b"pieces": b"".join(hashlib.sha1(PAYLOAD[i:i + piece_size]).digest()
                                    for i in range(0, len(PAYLOAD), piece_size))}
        announce = self.base + "/announce"
        descriptor = {b"info": info, b"announce": announce.encode()}
        if webseed:
            descriptor[b"url-list"] = self.base.encode() + b"/"
        path = self.root / (name + ".torrent")
        path.write_bytes(bencode(descriptor))
        return path, f"magnet:?xt=urn:btih:{hashlib.sha1(bencode(info)).hexdigest()}&tr={quote(announce, safe='')}"

    def test_torrent_import_copies_descriptor_and_downloads(self):
        self.server.seed_port = 1
        path, _ = self._torrent("webseed.bin", webseed=True)
        self.tool.import_torrents([str(path)])
        path.unlink()
        job, = self.wait_for(lambda jobs: any(job["stage"] == "done" for job in jobs))
        self.assertEqual(Path(job["output"]).read_bytes(), PAYLOAD)

    def test_magnet_follows_metadata_to_download(self):
        with socket.socket() as port:
            port.bind(("127.0.0.1", 0))
            self.server.seed_port = port.getsockname()[1]
        path, magnet = self._torrent("peer.bin")
        (self.root / "peer.bin").write_bytes(PAYLOAD)
        seed = subprocess.Popen([ARIA2, "--no-conf=true", "--check-integrity=true", "--enable-dht=false",
                                 "--enable-dht6=false", "--seed-ratio=0", f"--listen-port={self.server.seed_port}",
                                 f"--dir={self.root}", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(seed.wait, 5)
        self.addCleanup(seed.terminate)
        self.tool.enqueue(magnet)
        job, = self.wait_for(lambda jobs: any(job["stage"] == "done" for job in jobs), timeout=30)
        self.assertEqual(Path(job["output"]).read_bytes(), PAYLOAD)
