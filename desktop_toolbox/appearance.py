from pathlib import Path
from tempfile import NamedTemporaryFile

THEMES = ("system", "light", "dark")


def read_theme(path: Path) -> str:
    try:
        value = path.read_text(encoding="utf-8").strip()
    except (FileNotFoundError, UnicodeError):
        return "system"
    return value if value in THEMES else "system"


def save_theme(path: Path, theme: str):
    if theme not in THEMES:
        raise ValueError("请选择支持的主题。")
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete_on_close=False) as temp:
        temp.write(theme)
        temp.close()
        Path(temp.name).replace(path)


def set_caption_theme(window, theme: str):
    from System import Action
    from webview.platforms.winforms import DwmSetWindowAttribute

    form = window.native

    def update():
        hwnd = form.Handle.ToInt64()
        # Windows 11 caption and text colors. DEFAULT restores Windows personalization.
        default = 0xFFFFFFFF
        colors = {"system": (default, default), "dark": (0x171717, 0xFFFFFF),
                  "light": (0xF3F3F3, 0x181818)}
        background, foreground = colors[theme]
        DwmSetWindowAttribute(hwnd, 35, background)
        DwmSetWindowAttribute(hwnd, 36, foreground)
        if theme == "system":
            form.update_title_bar_theme()
        else:
            DwmSetWindowAttribute(hwnd, 20, int(theme == "dark"))

    form.Invoke(Action(update))
