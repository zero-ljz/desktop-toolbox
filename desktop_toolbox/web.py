"""Authenticated browser access to a running toolbox."""

import asyncio
import hmac
import json
import mimetypes
import os
import secrets
import socket
import threading
import time
import webbrowser
from contextlib import asynccontextmanager, suppress
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

import anyio
import segno
import uvicorn
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .transfer import network_addresses
from .transfer_http import TransferError, upload_name
from .web_rpc import Uploads, WebRPC

UI = Path(__file__).with_name("ui")
RPC_LIMIT = 16 * 1024 * 1024


async def small_body(request, limit):
    body = bytearray()
    async for block in request.stream():
        if len(body) + len(block) > limit:
            raise HTTPException(413, "请求过大。")
        body.extend(block)
    return body


class OpenFileResponse(FileResponse):
    """Serve the verified handle, including byte ranges, even if its path changes."""

    def __init__(self, source, name):
        self.source = source
        super().__init__(name, filename=name, media_type="application/octet-stream",
                         stat_result=os.fstat(source.fileno()))

    @asynccontextmanager
    async def _open_file(self):
        yield anyio.wrap_file(self.source)

    async def __call__(self, scope, receive, send):
        with self.source:
            # ASGI pathsend would reopen the pathname instead of using the handle.
            extensions = dict(scope.get("extensions", {}))
            extensions.pop("http.response.pathsend", None)
            await super().__call__({**scope, "extensions": extensions}, receive, send)


def application(api, uploads, host, port, tls, code, ticket):
    mimetypes.add_type("text/javascript", ".js")
    rpc = WebRPC(api, uploads)
    cookie = f"toolbox_{port}"
    session = secrets.token_urlsafe(32)
    scheme = "https" if tls else "http"
    failures = []
    ui_html = (UI / "index.html").read_text("utf-8").replace('<html lang="zh-CN">', '<html lang="zh-CN" data-browser>')

    def paired(request):
        return hmac.compare_digest(request.cookies.get(cookie, "").encode(), session.encode())

    async def home(request):
        return RedirectResponse("/app/")

    async def index(request):
        if paired(request):
            return HTMLResponse(ui_html)
        return FileResponse(UI / "pair.html")

    async def pair(request):
        now = time.monotonic()
        failures[:] = [stamp for stamp in failures if now - stamp < 60]
        value = bytes(await small_body(request, 128))
        if not hmac.compare_digest(value, ticket.encode()):
            if len(failures) >= 10:
                raise HTTPException(429, "尝试次数过多，请稍后再试。")
            if not hmac.compare_digest(value, code.encode()):
                failures.append(now)
                raise HTTPException(403, "配对码无效，请检查主机上显示的配对码。")
        response = Response(status_code=204)
        response.set_cookie(cookie, session, path="/app", httponly=True, samesite="strict", secure=tls)
        return response

    async def dispatch(request):
        try:
            obj = json.loads(await small_body(request, RPC_LIMIT))
        except (ValueError, UnicodeError):
            return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "无效的 JSON。"}})
        result = await run_in_threadpool(rpc.dispatch, obj)
        return Response(status_code=204) if result is None else JSONResponse(result)

    async def upload(request):
        try:
            name = upload_name(request.headers.get("x-file-name", ""))
            key = await uploads.receive(request, name)
        except TransferError as exc:
            raise HTTPException(exc.code, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(507, "无法保存上传文件，请检查主机可用空间。") from exc
        return JSONResponse({"fileId": key}, status_code=201)

    def result(request):
        tool, key = request.path_params["tool"], request.path_params["key"]
        attachment = request.query_params.get("download") == "1"
        if tool == "images":
            stream, name = api.images._output_source(key, int(request.query_params["taskId"]))
            return OpenFileResponse(stream, name)
        if tool in ("media", "transfer"):
            try:
                if tool == "media":
                    stream, name, _ = api.media._output_source(key, int(request.query_params["taskId"]))
                else:
                    stream, name, _ = api.transfer._source(key, received=True)
            except TransferError as exc:
                raise HTTPException(exc.code, str(exc)) from exc
            return OpenFileResponse(stream, name)
        if tool == "speech":
            name, text = api.speech._export_text(key, int(request.query_params["session"]))
            data, mime = text.encode(), "text/plain; charset=utf-8"
        elif tool == "synthesis":
            name, data, mime = "合成语音.wav", api.synthesis._result(int(key)), "audio/wav"
        elif tool == "removal":
            name, img = api.removal._export_image(int(key))
            mime = "image/png"
            data = None
            if request.method != "HEAD":
                buffer = BytesIO()
                img.save(buffer, "PNG")
                data = buffer.getvalue()
        else:
            raise HTTPException(404)
        disposition = "attachment" if attachment else "inline"
        response = Response(data, media_type=mime, headers={
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(name, safe='')}"})
        if data is None:
            # HEAD validates the image version without encoding the full PNG twice per download.
            del response.headers["content-length"]
        return response

    async def preview(request):
        settings = json.loads(await small_body(request, 8192))
        data = await run_in_threadpool(api.media._preview_bytes, request.path_params["key"], settings)
        return Response(data, media_type="video/mp4")

    async def problem(request, exc):
        return JSONResponse({"error": str(exc.detail) if isinstance(exc, HTTPException) else str(exc)},
                            status_code=exc.status_code if isinstance(exc, HTTPException) else 400)

    @asynccontextmanager
    async def lifespan(app):
        async def collect():
            while True:
                await asyncio.sleep(60)
                await run_in_threadpool(uploads.collect)
        task = asyncio.create_task(collect())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    routes = [
        Route("/", home), Route("/app/", index), Route("/app/index.html", index),
        Route("/app/pair", pair, methods=["POST"]),
        Route("/app/api/rpc", dispatch, methods=["POST"]),
        Route("/app/api/uploads", upload, methods=["POST"]),
        Route("/app/api/results/{tool}/{key}", result),
        Route("/app/api/preview/{key}", preview, methods=["POST"]),
        Mount("/app", StaticFiles(directory=UI)),
    ]
    app = Starlette(routes=routes, lifespan=lifespan,
                    exception_handlers={HTTPException: problem, ValueError: problem, KeyError: problem})

    async def access(request, call_next):
        local = request.scope["server"][0]
        hosts = {host.lower(), local}
        if local == "127.0.0.1":
            hosts.add("localhost")
        default_port = 443 if tls else 80
        authorities = {f"{h}:{port}" for h in hosts}
        if port == default_port:
            authorities.update(hosts)
        authority = request.headers.get("host", "").lower()
        if authority not in authorities:
            return Response(status_code=403)
        if request.method == "POST" and request.headers.get("origin") != f"{scheme}://{authority}":
            return Response("请从工具箱页面操作。", status_code=403)
        # All actions and results are under /api. The unauthenticated static UI contains no user data.
        if request.url.path.startswith("/app/api/") and not paired(request):
            return JSONResponse({"error": "请重新配对工具箱。"}, status_code=401)
        response = await call_next(request)
        response.headers.update({"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                                 "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                                 "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; "
                                 "media-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                                 "object-src 'none'; frame-ancestors 'none'; base-uri 'none'"})
        return response

    app.add_middleware(BaseHTTPMiddleware, dispatch=access)
    return app


class Listener:
    def __init__(self, api, uploads, host, port=0, cert=None, key=None):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.sock.bind((host, port))
            self.sock.listen(64)
            port = self.sock.getsockname()[1]
            self.code = f"{secrets.randbelow(10**8):08d}"
            ticket = secrets.token_urlsafe(32)
            address = (next(iter(network_addresses()), "127.0.0.1") if host == "0.0.0.0" else host)
            self.url = f"{'https' if cert else 'http'}://{address}:{port}/"
            self.link = self.url + "#" + ticket
            app = application(api, uploads, host, port, bool(cert), self.code, ticket)
            config = uvicorn.Config(app, loop="asyncio", http="h11", ws="none", lifespan="on",
                                    access_log=False, log_config=None, proxy_headers=False,
                                    ssl_certfile=cert, ssl_keyfile=key, timeout_graceful_shutdown=5)
            config.load()
            self.server = uvicorn.Server(config)
            self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [self.sock]},
                                           name="toolbox-web", daemon=True)
            self.thread.start()
            while not self.server.started:
                if not self.thread.is_alive():
                    raise OSError("网页服务启动失败。")
                time.sleep(.01)
        except BaseException:
            self.sock.close()
            raise

    def close(self):
        self.server.should_exit = True
        self.thread.join()
        self.sock.close()


class BrowserAccess:
    """Management methods exposed only to the native desktop window."""

    def __init__(self, api):
        self._api = api
        self._lock = threading.RLock()
        self._uploads = Uploads()
        self._local = self._lan = None
        self._closed = False

    def status(self):
        with self._lock:
            lan = self._lan
            return {"local": self._local.url if self._local else "", "addresses": network_addresses(),
                    "lan": lan.url if lan else "", "code": lan.code if lan else "",
                    "qr": segno.make_qr(lan.link).png_data_uri(scale=4) if lan else ""}

    def open_local(self):
        with self._lock:
            if self._closed:
                raise ValueError("程序正在退出。")
            if not self._local:
                self._local = Listener(self._api, self._uploads, "127.0.0.1")
            if not webbrowser.open(self._local.link):
                # Windowless Linux or a missing default browser: allow manual pairing.
                raise ValueError(f"请打开 {self._local.url} 并输入配对码 {self._local.code}。")
            return self.status()

    def share(self, address):
        with self._lock:
            if self._closed or address not in network_addresses():
                raise ValueError("请选择当前可用的局域网地址。")
            if not self._lan:
                self._lan = Listener(self._api, self._uploads, address)
            return self.status()

    def stop(self):
        with self._lock:
            if self._lan:
                self._lan.close()
                self._lan = None
            return self.status()

    def _close(self):
        with self._lock:
            self._closed = True
            for listener in (self._local, self._lan):
                if listener:
                    listener.close()


def run_web(model_dir, options):
    import signal
    import sys

    from .api import ToolboxAPI

    api = ToolboxAPI(model_dir=model_dir)
    uploads = Uploads()
    listener = None
    stopped = threading.Event()
    previous = {}
    try:
        listener = Listener(api, uploads, options.host, options.port, options.certfile, options.keyfile)
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous[sig] = signal.signal(sig, lambda *_: stopped.set())
        print(f"网页地址 {listener.url}\n配对码 {listener.code}", flush=True)
        if options.open_browser or (getattr(sys, "frozen", False) and getattr(sys.stdout, "name", None) == os.devnull):
            webbrowser.open(listener.link)
        while listener.thread.is_alive() and not stopped.wait(.5):
            pass
    finally:
        if listener:
            listener.close()
        try:
            api._close()
        finally:
            uploads.close()
            for sig, handler in previous.items():
                signal.signal(sig, handler)
