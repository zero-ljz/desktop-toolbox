import io
import json
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import quote, urlsplit
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

from desktop_toolbox.api import ToolboxAPI
from desktop_toolbox.web import BrowserAccess, Listener, parse_public_url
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

    def open_link(self, **request_headers):
        status, headers, _ = self.request("GET", urlsplit(self.listener.link).path, **request_headers)
        self.assertEqual(status, 303)
        self.assertEqual(headers["location"], "/app/")
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertIn("HttpOnly", headers["set-cookie"])
        self.cookie = headers["set-cookie"].partition(";")[0]
        return headers

    def rpc(self, method, *args):
        request = {"jsonrpc": "2.0", "id": 7, "method": method, "params": list(args)}
        status, _, data = self.request("POST", "/app/api/rpc", json.dumps(request))
        self.assertEqual(status, 200)
        return json.loads(data)

    def upload(self, name, data):
        status, _, response = self.request("POST", "/app/api/uploads", data, **{"X-File-Name": quote(name, safe="")})
        self.assertEqual(status, 201)
        return json.loads(response)["fileId"]

    def test_access_link_origin_and_explicit_rpc_methods(self):
        self.assertEqual(self.request("GET", "/app/")[0], 401)
        self.assertEqual(self.request("GET", "/app/api/results/media/x")[0], 401)
        self.assertEqual(self.request("GET", "/app/", Host="example.test")[0], 403)
        status, headers, _ = self.request("GET", "/app/access/invalid-key")
        self.assertEqual(status, 404)
        self.assertNotIn("set-cookie", headers)
        self.open_link()
        self.assertEqual(self.request("POST", "/app/api/rpc", b"{}", Origin="http://example.test")[0], 403)
        self.assertIn(b"data-browser", self.request("GET", "/app/")[2])
        self.assertEqual(self.rpc("get_theme")["result"], self.api.get_theme())
        self.assertEqual(self.rpc("components.details", "speech")["result"], self.api.components.details("speech"))
        self.rpc("set_theme", "dark")
        self.assertEqual(self.api.get_theme(), "dark")
        for method in ("browser.share", "browser.detect_public_ip", "_close", "ocr.import_files", "speech.record", "speech.export",
                       "transfer.open_folder", "components.open_location"):
            self.assertEqual(self.rpc(method)["error"]["code"], -32601)
        self.assertEqual(self.rpc("translate")["error"]["code"], -32602)
        self.assertEqual(self.request("POST", "/app/api/rpc", b'{"jsonrpc":"2.0","method":"get_theme"}')[0], 204)
        self.assertEqual(json.loads(self.request("POST", "/app/api/rpc", b'{')[2])["error"]["code"], -32700)

    def test_link_browser_can_read_hosts_but_cannot_write(self):
        path = self.directory / "hosts.fixture"
        path.write_bytes(b"127.0.0.1 localhost\n")
        self.open_link()
        with patch.object(self.api.hosts, "_path", path):
            self.assertEqual(self.rpc("hosts.snapshot")["result"]["path"], str(path))
            self.assertEqual(self.rpc("hosts.search", "localhost")["result"]["total"], 1)
            for name in ("preview", "apply", "validate"):
                self.assertEqual(self.rpc("hosts." + name)["error"]["code"], -32601)

    def test_upload_real_image_and_shared_file_lifetimes(self):
        self.open_link()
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
        self.open_link()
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
        self.open_link()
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
        self.open_link()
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
        self.open_link()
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

    def test_native_entry_reuses_server_and_old_link_is_revoked(self):
        access = BrowserAccess(self.api)
        self.addCleanup(access._uploads.close)
        self.addCleanup(access._close)
        with patch("desktop_toolbox.web.webbrowser.open", return_value=True) as opener:
            self.assertEqual(access.open_local()["local"], access.open_local()["local"])
            first, second = opener.call_args_list
            self.assertEqual(first.args[0], second.args[0])
        shared = access.share("127.0.0.1")
        self.assertTrue(shared["lan"] and shared["link"] and shared["qr"])
        self.listener = access._lan
        self.origin = self.listener.url.rstrip("/")
        self.open_link()
        _, port = self.listener.sock.getsockname()
        self.assertEqual(access.stop()["link"], "")
        access.share("0.0.0.0", port, "http://toolbox.example.test:40841")
        self.listener = access._lan
        self.assertEqual(self.listener.sock.getsockname(), ("0.0.0.0", port))
        self.assertNotEqual(urlsplit(self.listener.link).path, urlsplit(shared["link"]).path)
        authority = {"Host": "toolbox.example.test:40841", "Origin": "http://toolbox.example.test:40841"}
        self.assertEqual(self.request("GET", "/app/api/results/media/x", **authority)[0], 401)
        self.assertEqual(self.request("GET", urlsplit(shared["link"]).path, **authority)[0], 404)

    def test_public_network_host_without_public_url(self):
        self.listener = Listener(self.api, self.uploads, "0.0.0.0")
        self.addCleanup(self.listener.close)
        host = "203.0.113.10:40841"
        forwarded = {"X-Forwarded-Proto": "https"}
        self.assertEqual(self.request("GET", "/app/", Host="invalid.example:99999")[0], 403)
        headers = self.open_link(Host=host, **forwarded)
        self.assertNotIn("Secure", headers["set-cookie"].split("; "))
        self.assertIn(b"data-browser", self.request("GET", "/app/", Host=host)[2])
        rpc = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "get_theme"})
        self.assertEqual(self.request("POST", "/app/api/rpc", rpc, Host=host, Origin=f"http://{host}")[0], 200)
        self.assertEqual(self.request("POST", "/app/api/rpc", rpc, Host=host, Origin=f"https://{host}",
                                      **forwarded)[0], 403)

    def test_https_reverse_proxy_without_public_url(self):
        host = "toolbox.example.test:8443"
        proxy_headers = {"Host": host, "X-Forwarded-Proto": "https"}
        self.assertEqual(self.request("GET", "/app/", Host=host)[0], 403)
        headers = self.open_link(**proxy_headers)
        self.assertIn("Secure", headers["set-cookie"].split("; "))
        self.assertIn(b"data-browser", self.request("GET", "/app/", **proxy_headers)[2])
        rpc = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "get_theme"})
        self.assertEqual(self.request("POST", "/app/api/rpc", rpc, Origin=f"https://{host}", **proxy_headers)[0], 200)
        self.assertEqual(self.request("POST", "/app/api/rpc", rpc, Origin=f"http://{host}", **proxy_headers)[0], 403)

    def test_configured_public_url_generates_an_https_link(self):
        self.listener = Listener(self.api, self.uploads, "127.0.0.1", public_url="https://toolbox.example.test:8443/")
        self.addCleanup(self.listener.close)
        parts = urlsplit(self.listener.link)
        self.assertEqual((parts.scheme, parts.netloc), ("https", "toolbox.example.test:8443"))
        self.assertTrue(parts.path.startswith("/app/access/"))
        self.assertIn("Secure", self.open_link(Host=parts.netloc)["set-cookie"].split("; "))
        self.assertEqual(self.request("GET", "/app/", Host="unconfigured.example.test", **{
            "X-Forwarded-Host": parts.netloc,
        })[0], 403)

    def test_detect_public_ip_accepts_only_a_public_ipv4_response(self):
        browser = BrowserAccess(self.api)
        self.addCleanup(browser._uploads.close)
        self.addCleanup(browser._close)
        with patch("desktop_toolbox.web.urlopen") as open_url:
            response = open_url.return_value.__enter__.return_value
            response.read.return_value = b"8.8.4.4\n"
            self.assertEqual(browser.detect_public_ip(), "8.8.4.4")
            self.assertEqual(open_url.call_args.args[0].full_url, "https://api-ipv4.ip.sb/ip")
            response.read.assert_called_with(64)
            for payload in (b"10.1.0.13", b"224.0.1.1", b"2001:4860:4860::8888", b"invalid", b"\xff"):
                with self.subTest(payload=payload), self.assertRaisesRegex(ValueError, "无法检测公网 IPv4"):
                    response.read.return_value = payload
                    browser.detect_public_ip()
            open_url.side_effect = TimeoutError()
            with self.assertRaisesRegex(ValueError, "无法检测公网 IPv4"):
                browser.detect_public_ip()

    def test_public_url_is_a_browser_origin(self):
        self.assertEqual(parse_public_url("https://Toolbox.Example.test:443/"), ("https", "toolbox.example.test"))
        self.assertEqual(parse_public_url("https://[2001:0db8::1]:8443"), ("https", "[2001:db8::1]:8443"))
        for value in ("toolbox.example.test", "https://user@toolbox.example.test", "https://example.test/app/",
                      "https://example.test?", "https://example.test#", "https://example.test:0",
                      "https://example.test:65536"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_public_url(value)
