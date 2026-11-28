import io
import json
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import quote
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

from desktop_toolbox.api import ToolboxAPI
from desktop_toolbox.web import BrowserAccess, Listener
from desktop_toolbox.web_rpc import Uploads


class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.api = ToolboxAPI(self.directory / "models")
        self.uploads = Uploads()
        self.addCleanup(self.uploads.close)
        self.addCleanup(self.api._close)
        self.listener = Listener(self.api, self.uploads, "127.0.0.1")
        self.addCleanup(self.listener.close)
        self.cookie = ""
        self.origin = self.listener.url.rstrip("/")

    def request(self, method, path, body=None, **headers):
        connection = HTTPConnection("127.0.0.1", self.listener.sock.getsockname()[1], timeout=8)
        try:
            connection.request(method, path, body, {"Origin": self.origin, "Cookie": self.cookie, **headers})
            response = connection.getresponse()
            return response.status, dict((k.lower(), v) for k, v in response.getheaders()), response.read()
        finally:
            connection.close()

    def pair(self):
        status, headers, _ = self.request("POST", "/app/pair", self.listener.code)
        self.assertEqual(status, 204)
        self.assertIn("HttpOnly", headers["set-cookie"])
        self.cookie = headers["set-cookie"].partition(";")[0]

    def rpc(self, method, *args):
        request = {"jsonrpc": "2.0", "id": 7, "method": method, "params": list(args)}
        status, _, data = self.request("POST", "/app/api/rpc", json.dumps(request))
        self.assertEqual(status, 200)
        return json.loads(data)

    def upload(self, name, data):
        status, _, response = self.request("POST", "/app/api/uploads", data, **{"X-File-Name": quote(name, safe="")})
        self.assertEqual(status, 201)
        return json.loads(response)["fileId"]

    def test_pairing_origin_and_explicit_rpc_methods(self):
        self.assertIn(b"pair-form", self.request("GET", "/app/")[2])
        self.assertEqual(self.request("GET", "/app/api/results/media/x")[0], 401)
        self.assertEqual(self.request("POST", "/app/pair", self.listener.code, Origin="http://example.test")[0], 403)
        self.assertEqual(self.request("GET", "/app/", Host="example.test")[0], 403)
        self.pair()
        self.assertIn(b"data-browser", self.request("GET", "/app/")[2])
        self.assertEqual(self.rpc("get_theme")["result"], self.api.get_theme())
        self.assertEqual(self.rpc("components.details", "speech")["result"], self.api.components.details("speech"))
        self.rpc("set_theme", "dark")
        self.assertEqual(self.api.get_theme(), "dark")
        for method in ("browser.share", "_close", "ocr.import_files", "speech.record", "speech.export",
                       "transfer.open_folder", "components.open_location"):
            self.assertEqual(self.rpc(method)["error"]["code"], -32601)
        self.assertEqual(self.rpc("translate")["error"]["code"], -32602)
        self.assertEqual(self.request("POST", "/app/api/rpc", b'{"jsonrpc":"2.0","method":"get_theme"}')[0], 204)
        self.assertEqual(json.loads(self.request("POST", "/app/api/rpc", b'{')[2])["error"]["code"], -32700)

    def test_paired_browser_can_read_hosts_but_cannot_write(self):
        path = self.directory / "hosts.fixture"
        path.write_bytes(b"127.0.0.1 localhost\n")
        self.pair()
        with patch.object(self.api.hosts, "_path", path):
            self.assertEqual(self.rpc("hosts.snapshot")["result"]["path"], str(path))
            self.assertEqual(self.rpc("hosts.search", "localhost")["result"]["total"], 1)
            for name in ("preview", "apply", "validate"):
                self.assertEqual(self.rpc("hosts." + name)["error"]["code"], -32601)

    def test_upload_real_image_and_shared_file_lifetimes(self):
        self.pair()
        image = io.BytesIO()
        Image.new("RGB", (24, 16)).save(image, "PNG")
        key = self.upload("粘贴图片.png", image.getvalue())
        doc = self.rpc("files.import", "removal", [key])["result"]
        self.assertEqual(doc["size"], [24, 16])
        self.assertEqual(doc["name"], "粘贴图片.png")
        self.assertEqual(self.rpc("removal.current_document", 0)["result"], doc)
        self.assertIsNone(self.rpc("removal.current_document", doc["version"])["result"])
        self.api.removal._edit_count = 1
        route = "/app/api/results/removal/" + str(doc["version"])
        with patch.object(self.api.removal._image, "save", side_effect=AssertionError("unexpected encoding")):
            self.assertEqual(self.request("HEAD", route)[0], 200)
        self.assertTrue(self.request("GET", route)[2].startswith(b"\x89PNG"))
        self.assertIn("error", self.rpc("files.import", "removal", [key]))
        self.assertIn("error", self.rpc("files.import", "transfer", [str(self.directory)]))
        self.assertEqual(self.request("POST", "/app/api/uploads", b"bad", **{"X-File-Name": "..%2Ffile"})[0], 400)
        self.assertFalse(list(Path(self.uploads._root.name).iterdir()))
        key = self.upload("file.bin", b"123")
        self.rpc("files.import", "transfer", [key])
        item, = self.api.transfer.status()["files"]
        with self.api.transfer._source(item["id"])[0] as stream:
            self.assertEqual(stream.read(), b"123")
        self.uploads.collect()
        self.api.transfer.remove(item["id"])
        self.uploads.collect()
        self.assertFalse(list(Path(self.uploads._root.name).iterdir()))

    def test_versioned_downloads_and_cancellation(self):
        self.pair()
        self.api.synthesis._audio = b"RIFF-test"
        self.api.synthesis._version = 3
        status, headers, body = self.request("GET", "/app/api/results/synthesis/3?download=1")
        self.assertEqual((status, body), (200, b"RIFF-test"))
        self.assertIn("attachment", headers["content-disposition"])
        self.assertEqual(self.request("GET", "/app/api/results/synthesis/2")[0], 400)
        self.api.speech._segments = [{"text": "你好", "start": 0, "end": 1100}]
        self.api.speech._state["name"] = "测试.wav"
        self.assertIn("00:00:01,100\n你好", self.request("GET", "/app/api/results/speech/srt?session=0")[2].decode())
        self.assertEqual(self.request("GET", "/app/api/results/speech/txt?session=1")[0], 400)
        release = threading.Event()
        try:
            started = self.api._start("loading", release.wait)
            self.assertIn("error", self.rpc("cancel", started["taskId"] - 1))
            self.assertFalse(self.api._cancel.is_set())
            self.assertIn("result", self.rpc("cancel", started["taskId"]))
            self.assertTrue(self.api._cancel.is_set())
        finally:
            release.set()

    def test_media_result_checks_task_and_file_identity_and_supports_range(self):
        self.pair()
        path = self.directory / "输出.mp4"
        path.write_bytes(b"exported file")
        media = self.api.media
        media._items["video"] = {"output": str(path)}
        media._output_stats["video"] = path.stat()
        media._task_id = 4
        route = "/app/api/results/media/video?taskId="
        self.assertEqual(self.request("GET", route + "3")[0], 400)
        status, headers, body = self.request("GET", route + "4", Range="bytes=2-6")
        self.assertEqual((status, headers["content-range"], body), (206, "bytes 2-6/13", b"porte"))
        self.assertEqual(self.request("HEAD", route + "4")[1]["content-length"], "13")
        replacement = self.directory / "replacement"
        replacement.write_bytes(b"another file!")
        replacement.replace(path)
        self.assertEqual(self.request("GET", route + "4")[0], 409)

    def test_received_downloads_are_bound_to_the_completed_transfer(self):
        self.pair()
        temp = self.directory / "partial"
        temp.write_bytes(b"browser-download")
        transfer = self.api.transfer
        key, _ = transfer._begin(None, "receive", "sample.bin", temp.stat().st_size, None, "localhost")
        transfer._finish(key, temp=temp)
        route = "/app/api/results/transfer/" + key
        self.assertEqual(self.request("GET", route)[2], b"browser-download")
        (self.directory / "sample.bin").write_bytes(b"replacement")
        self.assertEqual(self.request("GET", route)[0], 409)
        transfer.clear_history()
        self.assertEqual(self.request("GET", route)[0], 404)

    def test_image_uploads_archive_and_stale_downloads(self):
        self.pair()
        data = io.BytesIO()
        Image.new("RGBA", (24, 16)).save(data, "PNG")
        handles = [self.upload("图片.png", data.getvalue()) for _ in range(2)]
        self.assertIn("result", self.rpc("files.import", "images", handles))
        self.uploads.collect()
        self.assertFalse(list(Path(self.uploads._root.name).iterdir()))
        state = self.rpc("images.status")["result"]
        options = {"format": "WEBP", "edge": 12, "quality": 81}
        self.assertIn("result", self.rpc("images.start", options, state["taskId"]))
        deadline = time.monotonic() + 4
        while self.api.images.status()["running"] and time.monotonic() < deadline:
            time.sleep(.01)
        state = self.rpc("images.status")["result"]
        prefix = "/app/api/results/images/"
        query = "?taskId=" + str(state["taskId"])
        single = self.request("GET", prefix + state["items"][0]["id"] + query)[2]
        self.assertEqual(self.request("HEAD", prefix + "zip" + query)[0], 200)
        with ZipFile(io.BytesIO(self.request("GET", prefix + "zip" + query)[2])) as archive:
            self.assertEqual(archive.namelist(), ["图片-转换.webp", "图片-转换 (2).webp"])
            self.assertEqual(archive.read(archive.namelist()[0]), single)
        self.assertIn("result", self.rpc("images.remove", "all", state["taskId"]))
        self.assertEqual(self.request("GET", prefix + "zip" + query)[0], 400)

    def test_native_entry_reuses_server_and_lan_pairing_is_revoked(self):
        access = BrowserAccess(self.api)
        self.addCleanup(access._uploads.close)
        self.addCleanup(access._close)
        with patch("desktop_toolbox.web.webbrowser.open", return_value=True) as opener:
            self.assertEqual(access.open_local()["local"], access.open_local()["local"])
            first, second = opener.call_args_list
            self.assertEqual(first.args[0], second.args[0])
        with patch("desktop_toolbox.web.network_addresses", return_value=["127.0.0.1"]):
            shared = access.share("127.0.0.1")
            self.assertTrue(shared["lan"] and shared["code"] and shared["qr"])
            ticket = access._lan.link
            self.assertEqual(access.stop()["lan"], "")
            access.share("127.0.0.1")
            self.assertNotEqual(access._lan.link, ticket)
