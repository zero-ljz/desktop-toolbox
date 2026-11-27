import sys
from pathlib import Path


def main():
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("请使用 Python 3.12 启动桌面工具箱。")

    import webview
    from .api import ToolboxAPI

    api = ToolboxAPI()
    page = Path(__file__).with_name("ui") / "index.html"
    window = webview.create_window(
        "桌面工具箱 · AI 翻译", str(page), js_api=api,
        width=1080, height=750, min_size=(650, 560),
    )
    window.events.closing += api._close
    webview.start(gui="edgechromium")


if __name__ == "__main__":
    main()
