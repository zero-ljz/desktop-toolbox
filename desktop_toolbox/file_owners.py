"""One-shot lookup of processes using a regular file on the toolbox host."""
import ctypes
import os
import stat
import sys
from pathlib import Path

import psutil


def _mac_pids(path):
    # proc_listpidspath(PROC_ALL_PIDS) returns bytes written, including for mapped files.
    lookup = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True).proc_listpidspath
    lookup.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_uint32,
                       ctypes.c_void_p, ctypes.c_int]
    capacity = 32
    while True:
        pids = (ctypes.c_int * capacity)()
        size = lookup(1, 0, os.fsencode(path), 0, pids, ctypes.sizeof(pids))
        if size < 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
        if size < ctypes.sizeof(pids):
            return pids[:size // ctypes.sizeof(ctypes.c_int)]
        capacity *= 2


def _linux_uses_file(proc, target, device, inode):
    with os.scandir(proc / "fd") as descriptors:
        for descriptor in descriptors:
            try:
                if os.path.samestat(descriptor.stat(), target):
                    return True
            except FileNotFoundError:
                continue  # The process closed this descriptor mid-scan.
    # A process can close its file descriptor and still use a memory mapping.
    with (proc / "maps").open("rb") as mappings:
        for line in mappings:
            fields = line.split(None, 5)
            if len(fields) >= 5 and fields[3] == device and fields[4] == inode:
                return True
    return False


def _linux_pids(target):
    device = f"{os.major(target.st_dev):02x}:{os.minor(target.st_dev):02x}".encode()
    inode = str(target.st_ino).encode()
    for pid in psutil.pids():
        try:
            if _linux_uses_file(Path("/proc") / str(pid), target, device, inode):
                yield pid
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue  # Exited or outside the current user's view.


def snapshot(filename):
    # Explorer's “Copy as path” includes quotes.
    if isinstance(filename, str) and filename.startswith('"') and filename.endswith('"'):
        filename = filename[1:-1]
    if not isinstance(filename, str) or "\0" in filename or not Path(filename).is_absolute():
        raise ValueError("请输入工具箱主机上的文件绝对路径。")
    path = Path(filename)
    try:
        target = path.stat()
        if not stat.S_ISREG(target.st_mode):
            raise ValueError("请选择单个普通文件。")
        if sys.platform == "win32":
            from .windows_file_owners import restart_manager_owners
            names = restart_manager_owners(str(path))
        else:
            pids = _mac_pids(path) if sys.platform == "darwin" else _linux_pids(target)
            names = dict.fromkeys(pids)

        rows = []
        for pid in sorted(names):
            try:
                name = psutil.Process(pid).name()
            except psutil.NoSuchProcess:
                continue
            except psutil.AccessDenied:
                name = names[pid] or "名称不可见"
            rows.append({"pid": pid, "name": name})
    except FileNotFoundError as exc:
        raise ValueError("文件不存在，可能已被移动或删除。") from exc
    except PermissionError as exc:
        raise ValueError("当前用户无权查询此文件。") from exc
    except OSError as exc:
        raise ValueError(f"查询文件占用失败：{exc}") from exc
    return rows
