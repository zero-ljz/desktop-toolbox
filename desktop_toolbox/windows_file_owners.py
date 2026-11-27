"""Read affected applications via the Windows Restart Manager API."""
import ctypes
from ctypes import wintypes as w


class _UniqueProcess(ctypes.Structure):
    _fields_ = [("pid", w.DWORD), ("started", w.FILETIME)]


class _ProcessInfo(ctypes.Structure):
    _fields_ = [
        ("process", _UniqueProcess), ("app_name", w.WCHAR * 256),
        ("service", w.WCHAR * 64), ("app_type", ctypes.c_int),
        ("status", w.ULONG), ("session", w.DWORD), ("restartable", w.BOOL),
    ]


def _check(code):
    if code:
        raise ctypes.WinError(code)


def restart_manager_owners(path):
    rm = ctypes.WinDLL("rstrtmgr")
    pointer = ctypes.POINTER
    rm.RmStartSession.argtypes = [pointer(w.DWORD), w.DWORD, w.LPWSTR]
    rm.RmRegisterResources.argtypes = [w.DWORD, w.UINT, pointer(w.LPCWSTR), w.UINT,
                                      pointer(_UniqueProcess), w.UINT, pointer(w.LPCWSTR)]
    rm.RmGetList.argtypes = [w.DWORD, pointer(w.UINT), pointer(w.UINT), pointer(_ProcessInfo), pointer(w.DWORD)]
    rm.RmEndSession.argtypes = [w.DWORD]

    session = w.DWORD()
    key = ctypes.create_unicode_buffer(33)  # CCH_RM_SESSION_KEY + 1
    _check(rm.RmStartSession(ctypes.byref(session), 0, key))
    try:
        _check(rm.RmRegisterResources(session, 1, (w.LPCWSTR * 1)(path), 0, None, 0, None))
        needed, count, reasons = w.UINT(), w.UINT(), w.DWORD()
        entries = None
        # The list may grow again between the size query and the next call.
        for _ in range(8):
            code = rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), entries, ctypes.byref(reasons))
            if code != 234:  # ERROR_MORE_DATA
                _check(code)
                if not count.value:
                    return {}
                return {entry.process.pid: entry.app_name or entry.service for entry in entries[:count.value]}
            count.value = needed.value
            entries = (_ProcessInfo * count.value)()
        raise ValueError("占用此文件的进程正在变化，请重新查询。")
    finally:
        rm.RmEndSession(session)
