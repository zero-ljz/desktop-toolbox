import concurrent.futures
import http.client
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote, urlsplit

from PIL import Image

from desktop_toolbox.transfer import TransferTool


class TransferTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = root / "inbox"
        self.file = root / "共享文件.txt"
        self.enterContext(patch("desktop_toolbox.transfer.network_addresses", return_value=["127.0.0.1"]))
        self.tool = TransferTool(root, lambda *args, **kwargs: [self.folder])
        self.tool.choose_folder()
        self.tool.start("127.0.0.1")
        self.addCleanup(self.tool.stop)
        self.url = urlsplit(self.tool.status()["url"])

    def request(self, method, route, body=None, headers=None):
        conn = http.client.HTTPConnection(self.url.hostname, self.url.port, timeout=4)
        try:
            conn.request(method, self.url.path + route, body=body, headers=headers or {})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def upload(self, name, data):
        return self.request("POST", "upload", data, {"X-File-Name": quote(name)})

    def wait_until(self, predicate):
        deadline = time.monotonic() + 4
        while not predicate():
            if time.monotonic() >= deadline:
                self.fail("等待传输状态变化超时")
            time.sleep(0.01)

    def partial_upload(self):
        conn = http.client.HTTPConnection(self.url.hostname, self.url.port, timeout=4)
        self.addCleanup(conn.close)
        conn.request("POST", self.url.path + "upload", b"partial", {"Content-Length": "999999", "X-File-Name": "test"})
        self.wait_until(lambda: any(j["bytes"] == 7 for j in self.tool.status()["jobs"]))
        return conn

    def test_fixed_port_and_public_host_do_not_require_toolbox_web_service(self):
        fixed_port = self.url.port
        old_path = self.url.path
        self.tool.stop()
        self.tool.start("0.0.0.0", fixed_port)
        self.url = urlsplit(self.tool.status()["url"])
        self.assertEqual(self.url.port, fixed_port)
        self.assertNotEqual(self.url.path, old_path)
        self.assertEqual(self.tool._server.server_address, ("0.0.0.0", fixed_port))
        public_host = f"share.example.test:{fixed_port}"
        direct = {"Host": public_host, "Origin": f"http://{public_host}"}
        self.assertEqual(self.request("GET", "files", headers=direct)[0], 200)
        self.assertEqual(self.request("POST", "text", b"public text", headers=direct)[0], 201)
        self.assertEqual(self.request("POST", "text", b"invalid origin", headers={
            **direct, "Origin": "http://other.example.test"})[0], 403)
        self.assertEqual(self.request("POST", "text", b"invalid spoof", headers={
            **direct, "Origin": f"https://{public_host}", "X-Forwarded-Proto": "https"})[0], 403)
        self.assertEqual(TransferTool(self.file.parent, None).connection_settings(),
                         {"address": "0.0.0.0", "port": fixed_port, "publicUrl": ""})

    def test_loopback_reverse_proxy_advertises_https_and_preserves_uploads(self):
        fixed_port = self.url.port
        self.tool.stop()
        self.tool.start("127.0.0.1", fixed_port, "https://share.example.test:8443")
        link = urlsplit(self.tool.status()["url"])
        self.assertEqual((link.scheme, link.netloc), ("https", "share.example.test:8443"))
        self.assertTrue(self.tool.status()["qr"])
        self.url = urlsplit(f"http://127.0.0.1:{fixed_port}{link.path}")
        external = {"Host": link.netloc, "Origin": f"https://{link.netloc}", "X-File-Name": "proxied.txt"}
        self.assertEqual(self.request("POST", "upload", b"proxied", headers=external)[0], 403)
        self.assertEqual(self.request("POST", "upload", b"proxied", headers={
            **external, "X-Forwarded-Proto": "https"})[0], 201)
        self.assertEqual((self.folder / "proxied.txt").read_bytes(), b"proxied")
        conn = http.client.HTTPConnection(self.url.hostname, self.url.port, timeout=4)
        try:
            conn.request("GET", "/app/")
            self.assertEqual(conn.getresponse().status, 404)
        finally:
            conn.close()

    def test_clipboard_image_and_files_share_the_same_list(self):
        with patch("desktop_toolbox.transfer.clipboard_content", return_value=Image.new("RGB", (5, 7))):
            self.tool.import_files(None)
        self.file.write_bytes(b"document")
        with patch("desktop_toolbox.transfer.clipboard_content", return_value=[str(self.file)]):
            self.tool.import_files(None)
        self.tool.import_files([str(self.file)])
        image, document = self.tool.status()["files"]
        code, data = self.request("GET", "download/" + image["id"])
        self.assertEqual((code, len(data)), (200, image["size"]))
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        self.tool.remove(image["id"])
        self.assertEqual(self.request("GET", "download/" + image["id"])[0], 404)
        self.assertEqual(self.request("GET", "download/" + document["id"]), (200, b"document"))

    def test_download_lifecycle(self):
        payload = b"example" * 100000
        self.file.write_bytes(payload)
        self.tool._add_files([self.file, self.file])
        status, body = self.request("GET", "files")
        self.assertEqual(status, 200)
        shared, = json.loads(body)["files"]
        self.assertEqual(shared["name"], self.file.name)
        route = "download/" + shared["id"]
        self.assertEqual(self.request("HEAD", route), (200, b""))
        self.assertEqual(self.request("GET", route), (200, payload))
        job, = self.tool.status()["jobs"]
        self.assertEqual((job["state"], job["bytes"]), ("done", len(payload)))
        self.file.write_bytes(b"changed")
        self.assertEqual(self.request("GET", route)[0], 409)
        self.tool.remove(shared["id"])
        self.assertEqual(self.request("GET", route)[0], 404)

    def test_concurrent_uploads_preserve_all_files(self):
        self.folder.mkdir()
        name = "照片 1.jpg"
        (self.folder / name).write_bytes(b"original")
        payloads = [b"", b"a" * 750000, b"b" * 510000]
        with concurrent.futures.ThreadPoolExecutor() as pool:
            results = [pool.submit(self.upload, name, data) for data in payloads]
        for result, data in zip(results, payloads):
            status, body = result.result()
            self.assertEqual(status, 201)
            self.assertEqual((self.folder / json.loads(body)["name"]).read_bytes(), data)
        self.assertEqual((self.folder / name).read_bytes(), b"original")
        self.assertEqual(len(list(self.folder.iterdir())), 4)

    def test_cancel_cleans_partial_file(self):
        self.partial_upload()
        key = self.tool.status()["jobs"][0]["id"]
        self.tool.clear_history()
        self.tool.cancel(key)
        self.wait_until(lambda: not list(self.folder.iterdir()))
        self.assertEqual(self.tool.status()["jobs"][0]["state"], "cancelled")
        self.tool.clear_history()
        self.assertFalse(self.tool.status()["jobs"])

    def test_disconnect_and_stop(self):
        self.partial_upload().close()
        self.wait_until(lambda: self.tool.status()["jobs"][0]["state"] == "failed")
        self.tool.clear_history()
        self.partial_upload()
        self.tool.stop()
        self.assertEqual(self.tool.status()["jobs"][0]["state"], "cancelled")
        self.assertFalse(list(self.folder.iterdir()))
        self.tool.start("127.0.0.1")
        self.assertNotEqual(self.url.path, urlsplit(self.tool.status()["url"]).path)

    def test_upload_setting_and_filename(self):
        self.tool.set_uploads(False)
        self.assertFalse(json.loads(self.request("GET", "files")[1])["uploads"])
        self.assertEqual(self.upload("file", b"")[0], 403)
        self.tool.set_uploads(True)
        self.assertEqual(self.upload("NUL.txt", b"")[0], 400)
        self.assertFalse(self.folder.exists())

    def test_text_round_trip_visibility_and_conditional_refresh(self):
        link = self.url.geturl()
        sent = "  链接 📎\nhttps://example.com/?a=1&b=2  "
        reply = "  回信\n第二行🙂  "
        self.tool.send_text(sent, link)
        status, body = self.request("GET", "files")
        self.assertEqual(status, 200)
        manifest = json.loads(body)
        self.assertEqual([item["text"] for item in manifest["texts"]], [sent])
        self.assertIsNone(json.loads(self.request("GET", "files?textVersion=" + manifest["textVersion"])[1])["texts"])
        self.assertEqual(self.request("POST", "text", reply.encode())[0], 201)
        inbox = self.tool.status()["texts"]
        self.assertEqual([(m["direction"], m["text"]) for m in inbox], [("receive", reply), ("send", sent)])
        self.assertEqual(inbox[0]["peer"], "127.0.0.1")
        self.assertEqual([m["text"] for m in json.loads(self.request("GET", "files")[1])["texts"]], [sent])
        self.assertFalse(self.folder.exists())
        self.tool.clear_texts(link, inbox[1]["id"])
        self.assertEqual([m["text"] for m in self.tool.status()["texts"]], [reply])

    def test_text_limits_and_closed_receiver(self):
        link = self.url.geturl()
        for data in (b" \n", b"\xff"):
            self.assertEqual(self.request("POST", "text", data)[0], 400)
        limit = "🙂" * 16384
        self.assertEqual(self.request("POST", "text", limit.encode())[0], 201)
        self.assertEqual(self.request("POST", "text", (limit + "!").encode())[0], 413)
        with self.assertRaises(ValueError):
            self.tool.send_text(limit + "!", link)
        self.tool.set_uploads(False)
        self.assertEqual(self.request("POST", "text", b"paused")[0], 403)
        self.tool.send_text("仍可发出", link)
        self.assertEqual(self.tool.status()["texts"][0]["text"], "仍可发出")

    def test_text_history_is_bounded_and_scoped_to_one_session(self):
        link = self.url.geturl()
        with concurrent.futures.ThreadPoolExecutor() as pool:
            list(pool.map(lambda n: self.tool.send_text(str(n), link), range(25)))
        items = self.tool.status()["texts"]
        self.assertEqual(len(items), 20)
        self.assertEqual(len({item["id"] for item in items}), 20)
        self.tool.stop()
        self.tool.start("127.0.0.1")
        self.assertEqual(self.tool.status()["texts"], [])
        with self.assertRaises(ValueError):
            self.tool.send_text("旧会话草稿", link)
        with self.assertRaises(ValueError):
            self.tool.clear_texts(link, items[0]["id"])


if __name__ == "__main__":
    unittest.main()
