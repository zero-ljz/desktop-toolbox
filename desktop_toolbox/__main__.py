import sys
from pathlib import Path


def main(model_dir=None):
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("请使用 Python 3.12 启动桌面工具箱。")

    import webview
    from .api import ToolboxAPI
    from .appearance import set_caption_theme

    api = ToolboxAPI(model_dir=model_dir, on_theme_change=lambda theme: set_caption_theme(window, theme),
                     file_dialog=lambda *args, **kwargs: window.create_file_dialog(*args, **kwargs))
    page = Path(__file__).with_name("ui") / "index.html"
    window = webview.create_window(
        "桌面工具箱", str(page), js_api=api,
        width=1080, height=750, min_size=(520, 560),
    )

    def bind_file_drop():
        from webview.dom import DOMEventHandler

        window.dom.get_element("#transfer-drop").on("drop", DOMEventHandler(api.transfer._drop, prevent_default=True))

    window.events.closing += api._close
    window.events.loaded += bind_file_drop
    window.events.shown += lambda: set_caption_theme(window, api.get_theme())
    webview.start(gui="edgechromium")


if __name__ == "__main__":
    main()
