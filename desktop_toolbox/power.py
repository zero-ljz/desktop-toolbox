"""Process-owned requests to inhibit idle sleep without changing power settings."""

import ctypes
import sys
import threading
from concurrent.futures import Future
from contextlib import closing

_GNOME = "org.gnome.SessionManager"
_POWER = "org.freedesktop.PowerManagement"
_SCREEN = "org.freedesktop.ScreenSaver"


def _linux_services(bus):
    from jeepney import DBus
    from jeepney.wrappers import unwrap_msg

    names, = unwrap_msg(bus.send_and_get_reply(DBus().ListNames(), timeout=3))
    return set(names)


def capabilities():
    if sys.platform in ("darwin", "win32"):
        return True, True
    if sys.platform == "linux":
        from jeepney.io.blocking import open_dbus_connection

        try:
            with closing(open_dbus_connection()) as bus:
                services = _linux_services(bus)
            system = _GNOME in services or _POWER in services
            return system, system and (_GNOME in services or _SCREEN in services)
        except Exception:
            # Standalone web mode may run outside a graphical login session.
            pass
    return False, False


def _linux_hold(display, reason):
    from jeepney import DBusAddress, new_method_call
    from jeepney.wrappers import unwrap_msg
    from jeepney.io.blocking import open_dbus_connection

    bus = open_dbus_connection()
    try:
        services = _linux_services(bus)

        def inhibit(service, path, interface, signature, args):
            call = new_method_call(DBusAddress(path, service, interface), "Inhibit", signature, args)
            unwrap_msg(bus.send_and_get_reply(call, timeout=3))

        if _GNOME in services:
            inhibit(_GNOME, "/org/gnome/SessionManager", _GNOME, "susu",
                    ("Desktop Toolbox", 0, reason, 4 | 8 if display else 4))
        else:
            inhibit(_POWER, "/org/freedesktop/PowerManagement/Inhibit", _POWER + ".Inhibit",
                    "ss", ("Desktop Toolbox", reason))
            if display:
                inhibit(_SCREEN, "/org/freedesktop/ScreenSaver", _SCREEN, "ss", ("Desktop Toolbox", reason))
    except BaseException:
        bus.close()
        raise
    # These services remove all of a client's cookies when its bus name disappears.
    return bus.close


def _windows_hold(display):
    # The request belongs to the calling thread. Keep it alive until release.
    stopped = threading.Event()
    ready = Future()

    def run():
        try:
            set_state = ctypes.WinDLL("kernel32", use_last_error=True).SetThreadExecutionState
            set_state.argtypes = [ctypes.c_uint32]
            set_state.restype = ctypes.c_uint32
            continuous = 0x80000000
            system_required, display_required = 1, 2
            if not set_state(continuous | system_required | (display_required if display else 0)):
                raise ctypes.WinError(ctypes.get_last_error())
        except Exception as exc:
            ready.set_exception(exc)
            return
        ready.set_result(None)
        try:
            stopped.wait()
        finally:
            set_state(continuous)

    thread = threading.Thread(target=run, name="keep-awake", daemon=True)
    thread.start()
    ready.result()

    def release():
        stopped.set()
        thread.join()

    return release


def acquire(display, reason):
    try:
        if sys.platform == "win32":
            return _windows_hold(display)
        if sys.platform == "darwin":
            from Foundation import NSActivityIdleDisplaySleepDisabled, NSActivityIdleSystemSleepDisabled, NSProcessInfo

            options = NSActivityIdleSystemSleepDisabled
            if display:
                options |= NSActivityIdleDisplaySleepDisabled
            process = NSProcessInfo.processInfo()
            activity = process.beginActivityWithOptions_reason_(options, reason)
            return lambda: process.endActivity_(activity)
        if sys.platform == "linux":
            return _linux_hold(display, reason)
    except Exception as exc:
        raise RuntimeError(f"主机无法开启保持唤醒：{exc}") from exc
    raise ValueError("当前系统不支持保持唤醒。")
