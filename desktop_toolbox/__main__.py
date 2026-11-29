import argparse
import json
import sys
from functools import partial
from pathlib import Path


def main(model_dir=None, argv=None, *, debug=False):
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("请使用 Python 3.12 启动桌面工具箱。")

    parser = argparse.ArgumentParser(description="桌面工具箱")
    parser.add_argument("--web", action="store_true", help="独立运行网页服务")
    parser.add_argument("--host", default="127.0.0.1", help="网页服务监听地址")
    parser.add_argument("--port", type=int, default=8765, help="网页服务端口，0 为自动选择")
    parser.add_argument("--public-url", default="", help="用于生成访问链接的对外网址（可选）")
    parser.add_argument("--certfile", help="HTTPS 证书链文件")
    parser.add_argument("--keyfile", help="HTTPS 私钥文件")
    parser.add_argument("--open-browser", action="store_true", help="启动后打开系统浏览器")
    options = parser.parse_args(argv)
    if options.web:
        if bool(options.certfile) != bool(options.keyfile):
            parser.error("--certfile 和 --keyfile 须同时提供。")
        if not 0 <= options.port <= 65535:
            parser.error("端口必须在 0 至 65535 之间。")
        from .web import run_web
        try:
            return run_web(model_dir, options)
        except (OSError, ValueError) as exc:
            parser.exit(1, f"网页服务启动失败：{exc}\n")

    import webview
    from .api import ToolboxAPI
    from .appearance import set_caption_theme

    caption = (lambda theme: set_caption_theme(window, theme)) if sys.platform == "win32" else None
    api = ToolboxAPI(model_dir=model_dir, on_theme_change=caption,
                     file_dialog=lambda *args, **kwargs: window.create_file_dialog(*args, **kwargs))
    from .web import BrowserAccess
    api.browser = BrowserAccess(api)
    page = Path(__file__).with_name("ui") / "index.html"
    window = webview.create_window(
        "桌面工具箱", str(page), js_api=api,
        width=1080, height=750, min_size=(520, 560),
    )

    def bind_file_drop():
        from webview.dom import DOMEventHandler

        def deliver(zone_id, event):
            # Only the native drop callback gets filesystem paths from WebView.
            paths = [file.get("pywebviewFullPath") for file in event["dataTransfer"]["files"]]
            if paths:
                window.run_js(f"document.getElementById({json.dumps(zone_id)}).dispatchEvent("
                              f"new CustomEvent('toolbox-files', {{detail: {json.dumps(paths)}}}))")

        for zone in window.dom.get_elements("[data-file-drop]"):
            zone.on("drop", DOMEventHandler(partial(deliver, zone.id), prevent_default=True))

    def close():
        api.browser._close()
        try:
            api._close()
        finally:
            api.browser._uploads.close()

    window.events.closing += close
    window.events.loaded += bind_file_drop
    if caption:
        window.events.shown += lambda: caption(api.get_theme())
    if debug:
        webview.settings["OPEN_DEVTOOLS_IN_DEBUG"] = False
    webview.start(gui="edgechromium" if sys.platform == "win32" else None, debug=debug)


if __name__ == "__main__":
    main(debug=True)
