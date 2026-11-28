import sys
import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules, copy_metadata


root = Path(SPECPATH).parent
macos = sys.platform == "darwin"
linux = sys.platform == "linux"
gui_data = []
gui_imports = []
gui_excludes = []
if linux:
    # gi.repository creates modules from the host's typelibs. Ship its Python
    # loader without running PyInstaller's hooks for the native GTK stack.
    gui_data = collect_data_files("gi.repository", include_py_files=True)
    gui_imports = ["webview.platforms.gtk", "gi.importer", "gi._gi_cairo", "cairo"]
    gui_imports += collect_submodules("gi.overrides")
    gui_excludes = ["webview.platforms.qt", "gi.repository"]
analysis = Analysis(
    [str(root / "scripts" / "portable.py")],
    pathex=[str(root)],
    binaries=collect_dynamic_libs("llama_cpp"),
    datas=[(str(root / "desktop_toolbox" / "ui"), "desktop_toolbox/ui"),
           (str(root / "desktop_toolbox" / "assets" / "silero-vad"), "desktop_toolbox/assets/silero-vad")]
          + copy_metadata("pywhispercpp") + collect_data_files("rapidocr") + gui_data,
    hiddenimports=["rapidocr.main"] + collect_submodules("zeroconf") + gui_imports,
    excludes=gui_excludes,
)
if linux:
    # WebKitGTK and its system processes must load matching GLib/GTK libraries.
    analysis.exclude_system_libraries(["libportaudio.so*"])
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz, analysis.scripts, [], exclude_binaries=True, name="DesktopToolbox",
    console=False, upx=False, target_arch="arm64" if macos else None,
)
bundle = COLLECT(exe, analysis.binaries, analysis.datas, name="DesktopToolbox", upx=False)

if macos:
    with (root / "pyproject.toml").open("rb") as config:
        version = tomllib.load(config)["project"]["version"]
    BUNDLE(
        bundle, name="DesktopToolbox.app", bundle_identifier="io.github.zero-ljz.desktop-toolbox",
        version=version, info_plist={
            "CFBundleVersion": version,
            "LSMinimumSystemVersion": "15.0",
            "NSMicrophoneUsageDescription": "桌面工具箱使用麦克风录制需要转写的语音。",
            "NSLocalNetworkUsageDescription": "桌面工具箱使用本地网络发现设备、诊断连接和传输文件。",
        },
    )
