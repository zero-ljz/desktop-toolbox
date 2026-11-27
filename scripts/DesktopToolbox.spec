import sys
import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, copy_metadata


root = Path(SPECPATH).parent
macos = sys.platform == "darwin"
analysis = Analysis(
    [str(root / "scripts" / "portable.py")],
    pathex=[str(root)],
    binaries=collect_dynamic_libs("llama_cpp"),
    datas=[(str(root / "desktop_toolbox" / "ui"), "desktop_toolbox/ui")]
          + copy_metadata("pywhispercpp") + collect_data_files("rapidocr"),
    hiddenimports=["rapidocr.main"],
)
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
            "NSLocalNetworkUsageDescription": "桌面工具箱使用本地网络在设备之间传输文件。",
        },
    )
