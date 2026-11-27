import sys
from pathlib import Path


def main(model_dir=None):
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("请使用 Python 3.12 启动桌面工具箱。")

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

        window.dom.get_element("#transfer-drop").on("drop", DOMEventHandler(api.transfer._drop, prevent_default=True))
        window.dom.get_element("#media-drop").on("drop", DOMEventHandler(api.media._drop, prevent_default=True))

    window.events.closing += api._close
    window.events.loaded += bind_file_drop
    if caption:
        window.events.shown += lambda: caption(api.get_theme())
    webview.start(gui="edgechromium" if sys.platform == "win32" else None)


if __name__ == "__main__":
    main()
