import errno
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import threading
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qs, quote, unquote


from .http_origin import browser_authority

ASSETS = Path(__file__).with_name("ui") / "transfer-client"
CONTENT_TYPES = {"": ("index.html", "text/html"), "client.css": ("client.css", "text/css"),
                 "client.js": ("client.js", "text/javascript"), "format.js": ("format.js", "text/javascript"),
                 "text.js": ("text.js", "text/javascript"), "clipboard.js": ("clipboard.js", "text/javascript"),
                 "toolbox.svg": ("../vendor/fluent-icons/toolbox.svg", "image/svg+xml")}
CHUNK = 256 * 1024
MAX_TEXT_BYTES = 64 * 1024


class TransferError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def disconnect(connection):
    with suppress(OSError):
        connection.shutdown(socket.SHUT_RDWR)
    # On Winsock a pending read on makefile() can outlive shutdown and close().
    # Detach before closing the handle so the stream cannot close a reused handle.
    with suppress(OSError):
        handle = connection.detach()
        if handle != -1:
            socket.close(handle)


class ShareServer(ThreadingHTTPServer):
    daemon_threads = False
    allow_reuse_address = os.name != "nt"
    allow_reuse_port = False

    def __init__(self, address, tool, *, port, advertised_address, public_origin):
        super().__init__((address, port), ShareRequest, bind_and_activate=False)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            self.server_bind()
            self.server_activate()
        except BaseException:
            self.server_close()
            raise
        self.tool = tool
        self.prefix = "/transfer/" + secrets.token_urlsafe(24) + "/"
        self.loopback = IPv4Address(self.server_address[0]).is_loopback
        scheme, authority = public_origin or ("http", browser_authority(f"{advertised_address}:{self.server_port}", "http"))
        self.url = f"{scheme}://{authority}{self.prefix}"
        self._sockets = set()
        self._lock = threading.Lock()

    def process_request(self, request, client_address):
        request.settimeout(45)
        with self._lock:
            if len(self._sockets) >= 32:
                super().shutdown_request(request)
                return
            self._sockets.add(request)
        super().process_request(request, client_address)

    def shutdown_request(self, request):
        super().shutdown_request(request)
        with self._lock:
            self._sockets.discard(request)

    def close_connections(self):
        with self._lock:
            for request in self._sockets:
                disconnect(request)


def upload_name(encoded):
    try:
        name = unquote(encoded, errors="strict")
    except UnicodeError:
        name = ""
    if (not name or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.endswith((".", " "))
            or PureWindowsPath(name).is_reserved() or len(name.encode("utf-16-le")) > 480):
        raise TransferError(400, "文件名无法在 Windows 上保存，请重命名后再试。")
    return name


class ShareRequest(BaseHTTPRequestHandler):
    server_version = "DesktopToolbox"
    sys_version = ""

    def log_message(self, *args):
        pass  # The request path contains the private session link.

    def _headers(self, code, mime, size, filename=None):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; "
                         "object-src 'none'; base-uri 'none'; form-action 'none'")
        if filename:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(filename, safe=""))
        self.end_headers()
        self._sent = True

    def _body(self, code, mime, body):
        self._headers(code, mime, len(body))
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code, value):
        self._body(code, "application/json; charset=utf-8", json.dumps(value, ensure_ascii=False).encode())

    def _browser_origin(self):
        hosts = self.headers.get_all("Host", [])
        forwarded = self.headers.get_all("X-Forwarded-Proto", [])
        scheme = "http"
        if (self.server.loopback and IPv4Address(self.client_address[0]).is_loopback
                and forwarded == ["https"]):
            scheme = "https"
        try:
            if len(hosts) != 1:
                raise ValueError()
            return f"{scheme}://{browser_authority(hosts[0], scheme)}"
        except ValueError as exc:
            raise TransferError(403, "无效的访问地址。") from exc

    def do_GET(self):
        self._sent = False
        try:
            prefix = self.path[:len(self.server.prefix)]
            if not hmac.compare_digest(prefix.encode(), self.server.prefix.encode()):
                raise TransferError(404, "共享链接无效，请重新扫码。")
            route, _, query = self.path[len(prefix):].partition("?")
            if self.command == "POST":
                origins = self.headers.get_all("Origin", [])
                if origins and origins != [self._browser_origin()]:
                    raise TransferError(403, "请从共享页面发送。")
                if route == "upload":
                    self._upload()
                elif route == "text":
                    self._receive_text()
                else:
                    raise TransferError(404, "找不到该操作。")
            elif route in CONTENT_TYPES:
                asset, mime = CONTENT_TYPES[route]
                self._body(200, mime + "; charset=utf-8", (ASSETS / asset).read_bytes())
            elif route == "files":
                version = parse_qs(query).get("textVersion", [None])[0]
                self._json(200, self.server.tool._manifest(version))
            elif route.startswith("download/"):
                self._download(route.removeprefix("download/"))
            else:
                raise TransferError(404, "找不到该文件。")
        except TransferError as exc:
            if not self._sent:
                with suppress(OSError):
                    self._json(exc.code, {"error": str(exc)})
        except OSError:
            if not self._sent:
                with suppress(OSError):
                    self._json(500, {"error": "读写失败，请检查文件权限和磁盘空间。"})

    do_HEAD = do_GET
    do_POST = do_GET

    @contextmanager
    def _job(self, direction, name, size):
        tool = self.server.tool
        key, folder = tool._begin(self.server, direction, name, size, self.connection, self.client_address[0])
        try:
            yield key, folder
        except (OSError, TransferError) as exc:
            if isinstance(exc, (ConnectionError, TimeoutError)):
                problem = TransferError(408, "连接已中断，请重新传输。")
            elif isinstance(exc, TransferError):
                problem = exc
            elif exc.errno == errno.ENOSPC:
                problem = TransferError(507, "接收目录的磁盘空间不足。")
            else:
                problem = TransferError(500, "读写失败，请检查文件权限和磁盘空间。")
            tool._finish(key, error=str(problem))
            raise problem

    def _copy(self, key, read, write, size):
        count = 0
        while count < size:
            block = read(min(CHUNK, size - count))
            if not block:
                raise TransferError(400, "文件传输中断，请重试。")
            write(block)
            count += len(block)
            self.server.tool._progress(key, count)

    def _download(self, file_id):
        tool = self.server.tool
        source, name, size = tool._source(file_id)
        with source:
            if self.command == "HEAD":
                self._headers(200, "application/octet-stream", size, filename=name)
                return
            with self._job("send", name, size) as (key, _):
                self._headers(200, "application/octet-stream", size, filename=name)
                self._copy(key, source.read, self.wfile.write, size)
                tool._finish(key)

    def _content_length(self):
        length = self.headers.get("Content-Length", "")
        if self.headers.get("Transfer-Encoding") or not re.fullmatch(r"[0-9]{1,19}", length):
            raise TransferError(411, "发送时需要提供有效的内容长度。")
        return int(length)

    def _receive_text(self):
        size = self._content_length()
        if size > MAX_TEXT_BYTES:
            raise TransferError(413, "每条文本最多 64 KiB，请分段发送。")
        data = self.rfile.read(size)
        if len(data) != size:
            raise TransferError(400, "文本传输中断，请重试。")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise TransferError(400, "文本须使用 UTF-8 编码。") from exc
        self.server.tool._receive_text(self.server, text, self.client_address[0])
        self._json(201, {"sent": True})

    def _upload(self):
        size = self._content_length()
        name = upload_name(self.headers.get("X-File-Name", ""))
        with self._job("receive", name, size) as (key, folder):
            folder.mkdir(parents=True, exist_ok=True)
            if size > shutil.disk_usage(folder).free:
                raise TransferError(507, "接收目录的磁盘空间不足。")
            with NamedTemporaryFile(dir=folder, prefix=".transfer-", suffix=".part", delete_on_close=False) as output:
                temp = Path(output.name)
                self._copy(key, self.rfile.read1, output.write, size)
                output.close()
                saved = self.server.tool._finish(key, temp=temp)
        self._json(201, {"name": saved})
