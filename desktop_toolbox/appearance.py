from pathlib import Path
from tempfile import NamedTemporaryFile

THEMES = ("system", "light", "dark")
NAVIGATION_MODES = ("side", "top")


def _read_preference(path: Path, choices: tuple[str, ...]) -> str:
    try:
        value = path.read_text(encoding="utf-8").strip()
    except (FileNotFoundError, UnicodeError):
        return choices[0]
    return value if value in choices else choices[0]


def _save_preference(path: Path, value: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete_on_close=False) as temp:
        temp.write(value)
        temp.close()
        Path(temp.name).replace(path)


def read_theme(path: Path) -> str:
    return _read_preference(path, THEMES)


def save_theme(path: Path, theme: str):
    if theme not in THEMES:
        raise ValueError("请选择支持的主题。")
    _save_preference(path, theme)


def read_navigation_mode(path: Path) -> str:
    return _read_preference(path, NAVIGATION_MODES)


def save_navigation_mode(path: Path, mode: str):
    if mode not in NAVIGATION_MODES:
        raise ValueError("请选择侧边或顶部导航。")
    _save_preference(path, mode)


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
