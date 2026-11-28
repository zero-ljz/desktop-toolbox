"""Assemble an AppDir and package it with a verified, pinned appimagetool."""

import hashlib
import os
import platform
import shutil
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen


TOOL_VERSION = "1.9.1"
TOOL_SHA256 = {
    "x86_64": "ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0",
    "aarch64": "f0837e7448a0c1e4e650a93bb3e85802546e60654ef287576f46c71c126a9158",
}


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def prepare_tool(cache):
    cache.mkdir(parents=True, exist_ok=True)
    arch = platform.machine()
    digest = TOOL_SHA256[arch]
    url = f"https://github.com/AppImage/appimagetool/releases/download/{TOOL_VERSION}/appimagetool-{arch}.AppImage"
    tool = cache / f"appimagetool-{TOOL_VERSION}-{arch}.AppImage"
    if not tool.is_file() or _digest(tool) != digest:
        print(f"下载 appimagetool {TOOL_VERSION}…", flush=True)
        with NamedTemporaryFile(dir=cache, delete_on_close=False) as temp:
            with urlopen(url, timeout=120) as response:
                shutil.copyfileobj(response, temp)
            temp.close()
            downloaded = Path(temp.name)
            if _digest(downloaded) != digest:
                raise ValueError("appimagetool SHA-256 校验失败。")
            downloaded.chmod(0o755)
            downloaded.replace(tool)
    tool.chmod(0o755)
    return tool


def build_appimage(bundle, output, tool, root, version):
    appdir = output.parent / "DesktopToolbox.AppDir"
    binary_dir = appdir / "usr/bin"
    binary_dir.parent.mkdir(parents=True)
    # Keep PyInstaller's executable next to its _internal directory.
    bundle.rename(binary_dir)
    assets = root / "scripts/linux"
    shutil.copy2(assets / "AppRun", appdir / "AppRun")
    (appdir / "AppRun").chmod(0o755)
    shutil.copy2(assets / "desktop-toolbox.desktop", appdir)
    icon = root / "desktop_toolbox/ui/vendor/fluent-icons/toolbox.svg"
    shutil.copy2(icon, appdir / "desktop-toolbox.svg")
    (appdir / ".DirIcon").symlink_to("desktop-toolbox.svg")

    # Reuse the runtime embedded in the pinned tool instead of downloading a
    # mutable "continuous" runtime while building the application.
    offset = int(subprocess.check_output([tool, "--appimage-offset"], text=True).strip())
    if not 0 < offset < tool.stat().st_size:
        raise ValueError("appimagetool 的运行时偏移无效。")
    runtime = output.parent / "appimage-runtime"
    with tool.open("rb") as source:
        runtime.write_bytes(source.read(offset))
    env = dict(os.environ, ARCH=platform.machine(), VERSION=version, APPIMAGE_EXTRACT_AND_RUN="1")
    # appimagetool's GLib parser can reject non-ASCII absolute paths even with
    # a UTF-8 locale. Keep its arguments relative to the staging directory.
    subprocess.run([tool.resolve(), "--runtime-file", runtime.name, appdir.name, output.name],
                   cwd=output.parent, env=env, check=True)
    output.chmod(0o755)
    # Validate the resulting runtime without needing FUSE on the build host.
    subprocess.run([output, "--appimage-version"], check=True)
