import json
import os
import sys
from functools import partial
from pathlib import Path


def main(model_dir=None):
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("请使用 Python 3.12 启动桌面工具箱。")

    if sys.platform == "linux":
        os.environ["QT_API"] = "pyside6"

    import webview
    from .api import ToolboxAPI
    from .appearance import set_caption_theme

    caption = (lambda theme: set_caption_theme(window, theme)) if sys.platform == "win32" else None
    api = ToolboxAPI(model_dir=model_dir, on_theme_change=caption,
                     file_dialog=lambda *args, **kwargs: window.create_file_dialog(*args, **kwargs))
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

    window.events.closing += api._close
    window.events.loaded += bind_file_drop
    if caption:
        window.events.shown += lambda: caption(api.get_theme())
    gui = "edgechromium" if sys.platform == "win32" else "qt" if sys.platform == "linux" else None
    webview.start(gui=gui)


if __name__ == "__main__":
    main()
