"""Bytes allocated to a file, including the filesystem's sparse-file accounting."""
import os

if os.name == "nt":
    import ctypes
    import stat
    from ctypes import wintypes

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _compressed_size = _kernel.GetCompressedFileSizeW
    _compressed_size.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    _compressed_size.restype = wintypes.DWORD

    class _StandardInfo(ctypes.Structure):
        _fields_ = [
            ("AllocationSize", ctypes.c_longlong), ("EndOfFile", ctypes.c_longlong),
            ("NumberOfLinks", wintypes.DWORD), ("DeletePending", wintypes.BYTE),
            ("Directory", wintypes.BYTE),
        ]

    _open = _kernel.CreateFileW
    _open.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                      wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _open.restype = wintypes.HANDLE
    _query = _kernel.GetFileInformationByHandleEx
    _query.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.POINTER(_StandardInfo), wintypes.DWORD]
    _query.restype = wintypes.BOOL
    _close = _kernel.CloseHandle
    _close.argtypes = [wintypes.HANDLE]
    _close.restype = wintypes.BOOL

    def allocated_bytes(path, info):
        path = os.fspath(path)
        if info.st_file_attributes & (stat.FILE_ATTRIBUTE_SPARSE_FILE | stat.FILE_ATTRIBUTE_COMPRESSED):
            high = wintypes.DWORD()
            ctypes.set_last_error(0)
            low = _compressed_size(path, ctypes.byref(high))
            if low == 0xFFFFFFFF and ctypes.get_last_error():
                raise ctypes.WinError(ctypes.get_last_error())
            return (high.value << 32) | low

        # FILE_READ_ATTRIBUTES, share read/write/delete, OPEN_EXISTING.
        handle = _open(path, 0x80, 7, None, 3, 0, None)
        if handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            result = _StandardInfo()
            if not _query(handle, 1, ctypes.byref(result), ctypes.sizeof(result)):  # FileStandardInfo
                raise ctypes.WinError(ctypes.get_last_error())
            return result.AllocationSize
        finally:
            _close(handle)
else:
    def allocated_bytes(path, info):
        # POSIX st_blocks uses 512-byte units, including on APFS. Zero is valid.
        return info.st_blocks * 512
