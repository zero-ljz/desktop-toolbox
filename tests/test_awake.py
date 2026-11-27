import threading
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from desktop_toolbox import power
from desktop_toolbox.awake import AwakeTool
from desktop_toolbox.media import MediaTool
from desktop_toolbox.model import check_cancel
from desktop_toolbox.speech import SpeechTool


class AwakeTests(unittest.TestCase):
    def setUp(self):
        self.tool = AwakeTool()
        self.acquire = self.enterContext(patch.object(power, "acquire", side_effect=lambda *_: Mock()))
        self.addCleanup(self.tool._close)

    def test_replaced_timer_cannot_stop_new_session_and_expiry_preserves_task(self):
        with self.tool._task("转写", True):
            self.assertEqual(self.tool.start(1)["remaining"], 60)
            old_timer = self.tool._timer
            release = self.tool._manual
            self.tool.start(2, True)
            release.assert_called_once()
            old_timer.function(*old_timer.args)  # A cancelled callback can already be waiting on the lock.
            self.assertTrue(self.tool.status()["display"])
            timer = self.tool._timer
            timer.function(*timer.args)
            self.assertEqual(self.tool.status(), dict(manual=False, display=False, remaining=None, tasks=["转写"]))
        self.assertFalse(self.tool.status()["tasks"])

    def test_invalid_settings_and_failed_acquisition_preserve_manual_hold(self):
        self.tool.start(None)
        for minutes in (-1, 0, 1.5, True, "60"):
            with self.assertRaises(ValueError):
                self.tool.start(minutes)
        self.acquire.side_effect = RuntimeError("系统拒绝请求")
        with self.assertRaises(RuntimeError):
            self.tool.start(1, True)
        self.assertEqual(self.tool.status(), dict(manual=True, display=False, remaining=None, tasks=[]))
        self.tool.stop()
        self.assertFalse(self.tool.status()["manual"])

    def test_shutdown_releases_overlaps_once_and_prevents_late_acquisition(self):
        with self.tool._task("转写", True), self.tool._task("转码", True):
            self.tool.start(1, True)
            releases = [self.tool._manual, *self.tool._tasks]
            self.tool._close()
            self.tool._close()
            with self.assertRaises(ValueError), self.tool._task("新任务", True):
                self.fail("closed")
        for release in releases:
            release.assert_called_once()

    def test_media_failure_and_speech_cancellation_release_their_own_requests(self):
        engine = Mock()
        folder = Path(self.enterContext(TemporaryDirectory()))
        speech = SpeechTool(folder, None, engine, self.tool)
        media = MediaTool(engine, None, self.tool)
        self.addCleanup(speech._close)
        self.addCleanup(media._close)
        started = threading.Event()

        def listen(*args):
            started.set()
            speech._cancel.wait(5)
            check_cancel(speech._cancel)

        self.tool.start(None)
        speech._update(ready=True)
        with patch.object(speech, "_listen", side_effect=listen):
            speech.record("auto", True)
            self.assertTrue(started.wait(3))
            media._items["one"] = {}

            def export(*args):
                self.assertCountEqual(self.tool.status()["tasks"], ["语音转写", "音视频转换"])
                raise ValueError("导出失败")

            with patch.object(media, "_export", side_effect=export):
                with media._lock:
                    media.start({"keepAwake": True}, {})
                    worker = media._worker
                worker.join(3)
            self.assertEqual(media.status()["items"][0]["detail"], "导出失败")
            self.assertEqual(self.tool.status()["tasks"], ["语音转写"])
            speech._close()
        self.assertEqual(speech.status()["stage"], "cancelled")
        self.assertTrue(self.tool.status()["manual"])
        self.assertEqual(self.tool.status()["tasks"], [])


class NativePowerTests(unittest.TestCase):
    def test_windows_releases_execution_state_on_the_thread_that_requested_it(self):
        calls = []
        kernel = Mock()

        def set_state(flags):
            calls.append((threading.get_ident(), flags))
            return 1

        kernel.SetThreadExecutionState.side_effect = set_state
        with patch.object(power.ctypes, "WinDLL", create=True, return_value=kernel):
            release = power._windows_hold(True)
            release()
        caller, flags = calls[0]
        self.assertNotEqual(caller, threading.get_ident())
        self.assertEqual(flags, 0x80000003)
        self.assertEqual(calls[1:], [(caller, 0x80000000)])

    @unittest.skipUnless(find_spec("jeepney"), "Linux session bus dependency")
    def test_linux_screen_failure_releases_partial_system_hold(self):
        from jeepney import HeaderFields
        bus = Mock()
        services = [power._POWER, power._SCREEN]
        with patch("jeepney.io.blocking.open_dbus_connection", return_value=bus), \
             patch("jeepney.wrappers.unwrap_msg", side_effect=[(services,), (1,), RuntimeError("denied")]):
            with self.assertRaisesRegex(RuntimeError, "denied"):
                power._linux_hold(True, "测试")
        calls = [call.args[0] for call in bus.send_and_get_reply.call_args_list]
        self.assertEqual([m.header.fields[HeaderFields.member] for m in calls], ["ListNames", "Inhibit", "Inhibit"])
        self.assertEqual(calls[-1].header.fields[HeaderFields.destination], power._SCREEN)
        bus.close.assert_called_once()
