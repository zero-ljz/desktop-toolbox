"""Build a Windows x64 archive, macOS arm64 disk image, or native Linux AppImage."""

import ctypes.util
import os
import platform
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
NAME = "DesktopToolbox"


def main():
    if sys.platform == "darwin" and platform.machine() == "arm64":
        suffix = "macos-arm64.dmg"
    elif sys.platform == "linux" and platform.machine() in {"x86_64", "aarch64"}:
        arch = "arm64" if platform.machine() == "aarch64" else "x64"
        suffix = f"linux-{arch}.AppImage"
        from appimage import prepare_tool, build_appimage

        if not ctypes.util.find_library("portaudio"):
            raise SystemExit("构建需要 PortAudio 系统库；Debian/Ubuntu 请安装 libportaudio2。")
        appimagetool = prepare_tool(ROOT / "dist" / ".tools")
    elif sys.platform == "win32" and platform.machine().lower() in {"amd64", "x86_64"}:
        suffix = "windows-x64-portable.7z"
        seven_zip = shutil.which("7z") or Path(os.environ["ProgramFiles"]) / "7-Zip" / "7z.exe"
        if not Path(seven_zip).is_file():
            raise SystemExit("请安装 7-Zip，或将 7z.exe 所在目录加入 PATH。")
    else:
        raise SystemExit("请在原生 Apple Silicon macOS、Windows x64 或 Linux x86_64 / ARM64 环境中构建。")

    with (ROOT / "pyproject.toml").open("rb") as config:
        version = tomllib.load(config)["project"]["version"]
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    archive = dist / f"{NAME}-{version}-{suffix}"

    # Only archive a fresh bundle. An extracted copy may already hold user models.
    with TemporaryDirectory(dir=dist) as temp:
        stage = Path(temp)
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--distpath", stage, "--workpath", stage / "build",
            ROOT / "scripts" / f"{NAME}.spec",
        ], check=True, cwd=ROOT)
        staged_archive = stage / archive.name
        if sys.platform == "darwin":
            image_root = stage / "image"
            image_root.mkdir()
            app = (stage / f"{NAME}.app").rename(image_root / f"{NAME}.app")
            (image_root / "Applications").symlink_to("/Applications", target_is_directory=True)
            subprocess.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
            subprocess.run(["hdiutil", "create", "-srcfolder", image_root, "-volname", NAME,
                            "-fs", "HFS+", "-format", "UDZO", staged_archive], check=True)
            subprocess.run(["hdiutil", "verify", staged_archive], check=True)
        elif sys.platform == "linux":
            build_appimage(stage / NAME, staged_archive, appimagetool, ROOT, version)
        else:
            subprocess.run([seven_zip, "a", "-t7z", "-mx=9", "-m0=LZMA2:d=64m", "-mf=off",
                            staged_archive, NAME], check=True, cwd=stage)
            subprocess.run([seven_zip, "t", staged_archive], check=True)
        staged_archive.replace(archive)
    print(archive)


if __name__ == "__main__":
    main()
