"""Replace the system Hosts file with the reviewed bytes, retaining its access controls."""

import base64
import ctypes
import hashlib
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

from .process_env import external_environment


CHANGED = "Hosts 文件已被其他程序修改，请重新读取并预览。"


def system_path():
    if sys.platform != "win32":
        return Path("/etc/hosts")
    buffer = ctypes.create_unicode_buffer(32768)
    if not ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer)):
        raise ctypes.WinError()
    return Path(buffer.value) / "drivers/etc/hosts"


def digest(data):
    return hashlib.sha256(data).hexdigest()


# Stage on the target volume, retain the system file's metadata, and check both
# digests after authorization. Only the fixed script is evaluated by the shell.
_POSIX_WRITE = """
set -eu
target=$1 source=$2 original=$3 proposed=$4
[ -f "$target" ] && [ ! -L "$target" ] || exit 1
stage=$(mktemp -d "$target.XXXXXXXX")
tmp=$stage/hosts
trap 'rm -f "$tmp"; rmdir "$stage"' EXIT
if [ "$(uname)" = Darwin ]; then
    cp -p "$target" "$tmp"
    checksum() { shasum -a 256 < "$1"; }
else
    cp --preserve=all "$target" "$tmp"
    checksum() { sha256sum < "$1"; }
fi
cat "$source" > "$tmp"
sum=$(checksum "$tmp")
[ "${sum%% *}" = "$proposed" ] || exit 1
sum=$(checksum "$target")
[ "${sum%% *}" = "$original" ] || { echo HOSTS_CHANGED >&2; exit 1; }
mv -f "$tmp" "$target"
"""


def _posix_write(path, source, original, proposed):
    cmd = ["/usr/bin/env", "-i", "PATH=/usr/bin:/bin:/usr/sbin:/sbin", "/bin/sh", "-c",
           _POSIX_WRITE, "hosts", str(path), str(source), original, proposed]
    if not (os.access(path.parent, os.W_OK) and os.access(path, os.W_OK)):
        if sys.platform == "darwin":
            cmd = ["/usr/bin/osascript", "-e", "on run argv", "-e",
                   'do shell script (item 1 of argv) with administrator privileges with prompt "桌面工具箱需要更新系统 Hosts 文件。"',
                   "-e", "end run", shlex.join(cmd)]
        else:
            if not Path("/usr/bin/pkexec").is_file():
                raise ValueError("更新系统 Hosts 需要安装 polkit（pkexec）。")
            cmd = ["/usr/bin/pkexec", *cmd]
    return subprocess.run(cmd, capture_output=True, env=external_environment())


def _ps_path(path):
    # PowerShell also treats some Unicode quotation marks as delimiters.
    encoded = base64.b64encode(str(path).encode("utf-8")).decode("ascii")
    return f"([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}')))"


def _windows_write(path, source, original, proposed):
    # ReplaceFile (via File.Replace) carries forward the destination ACL.
    script = f"""
$ErrorActionPreference = 'Stop'
$target = {_ps_path(path)}
$source = {_ps_path(source)}
$tmp = $target + '.' + [guid]::NewGuid()
try {{
    if ((Get-Item -LiteralPath $target).Attributes -band [IO.FileAttributes]::ReparsePoint) {{ exit 1 }}
    $bytes = [IO.File]::ReadAllBytes($source)
    $hash = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($bytes)).Replace('-', '')
    if ($hash -ne '{proposed}') {{ exit 1 }}
    [IO.File]::WriteAllBytes($tmp, $bytes)
    if ((Get-FileHash -LiteralPath $target).Hash -ne '{original}') {{ exit 23 }}
    [IO.File]::Replace($tmp, $target, [System.Management.Automation.Language.NullString]::Value)
}} catch [UnauthorizedAccessException] {{ exit 5 }}
finally {{ if ([IO.File]::Exists($tmp)) {{ [IO.File]::Delete($tmp) }} }}
"""
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    exe = system_path().parents[2] / "WindowsPowerShell/v1.0/powershell.exe"
    args = [str(exe), "-NoProfile", "-NonInteractive"]
    options = dict(capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    result = subprocess.run([*args, "-EncodedCommand", encoded], **options)
    if result.returncode == 5:
        launcher = ("$ErrorActionPreference='Stop'; $p=Start-Process -FilePath "
                    + _ps_path(exe) + " -Verb RunAs -WindowStyle Hidden -Wait -PassThru "
                    + f"-ArgumentList '-NoProfile -NonInteractive -EncodedCommand {encoded}'; exit $p.ExitCode")
        result = subprocess.run([*args, "-Command", launcher], **options)
    return result


def replace_hosts(path, content, original):
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "proposed.hosts"
        source.write_bytes(content)
        write = _windows_write if sys.platform == "win32" else _posix_write
        result = write(path, source, original, digest(content))
    if result.returncode == 23 or b"HOSTS_CHANGED" in result.stderr:
        raise ValueError(CHANGED)
    if result.returncode:
        raise ValueError("未能写入 Hosts。请检查系统授权、文件权限及是否被其他程序占用。")
