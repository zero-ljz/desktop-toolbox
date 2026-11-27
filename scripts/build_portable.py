"""Build the Windows x64 portable .7z archive."""

import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
NAME = "DesktopToolbox"


def main():
    seven_zip = shutil.which("7z") or Path(os.environ["ProgramFiles"]) / "7-Zip" / "7z.exe"
    if not Path(seven_zip).is_file():
        raise SystemExit("请安装 7-Zip，或将 7z.exe 所在目录加入 PATH。")

    with (ROOT / "pyproject.toml").open("rb") as config:
        version = tomllib.load(config)["project"]["version"]
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    archive = dist / f"{NAME}-{version}-windows-x64-portable.7z"

    # Only archive a fresh bundle. An extracted copy may already hold user models.
    with TemporaryDirectory(dir=dist) as temp:
        stage = Path(temp)
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--onedir", "--windowed", "--noupx",
            "--name", NAME, "--distpath", stage, "--workpath", stage / "build",
            "--specpath", stage, "--paths", ROOT,
            "--add-data", f"{ROOT / 'desktop_toolbox' / 'ui'}:desktop_toolbox/ui",
            "--collect-binaries", "llama_cpp", "--copy-metadata", "pywhispercpp",
            "--collect-data", "rapidocr", "--hidden-import", "rapidocr.main",
            ROOT / "scripts" / "portable.py",
        ], check=True, cwd=ROOT)
        staged_archive = stage / archive.name
        subprocess.run([seven_zip, "a", "-t7z", "-mx=9", "-m0=LZMA2:d=64m", "-mf=off",
                        staged_archive, NAME], check=True, cwd=stage)
        subprocess.run([seven_zip, "t", staged_archive], check=True)
        staged_archive.replace(archive)
    print(archive)


if __name__ == "__main__":
    main()
