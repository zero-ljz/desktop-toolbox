import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from pywhispercpp.model import Segment

from desktop_toolbox.speech import SpeechTool
from desktop_toolbox.transcription import RATE, transcribe


class SpeechTests(unittest.TestCase):
    def test_sound_cues_do_not_obscure_speech_or_change_its_timestamps(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "model"
            path.touch()
            blocks = ((RATE, samples) for samples in [np.ones(RATE, dtype=np.float32)])
            with patch("desktop_toolbox.transcription.audio_blocks", return_value=blocks), \
                    patch("pywhispercpp.model.Model") as model:
                def recognize(samples, new_segment_callback, abort_callback):
                    for i, text in enumerate(("[MUSIC PLAYING]", "（音樂）", "♪ ♫", "[music] 你好（测试）")):
                        new_segment_callback(Segment(i * 10, i * 10 + 10, text))

                model.return_value.transcribe.side_effect = recognize
                events = []
                transcribe(None, path, "zh", lambda **event: events.append(event), None, threading.Event())
            self.assertEqual([e["segment"] for e in events if "segment" in e],
                             [{"start": 1300, "end": 1400, "text": "你好（测试）"}])

    def test_stop_during_cleanup_keeps_results_and_releases_next_session(self):
        cleaning = threading.Event()
        release = threading.Event()

        @contextmanager
        def awake(*args):
            yield
            cleaning.set()
            release.wait(5)

        with tempfile.TemporaryDirectory() as tmp:
            speech = SpeechTool(Path(tmp), None, Mock())
            speech._update(ready=True)
            with patch.object(speech._awake, "_task", awake), patch.object(speech, "_listen") as listen:
                def finish(*args):
                    with speech._lock:
                        speech._segments.append({"start": 0, "end": 100, "text": "你好"})
                    return {"stage": "done", "elapsed": 0.1}

                listen.side_effect = finish
                speech.record("zh")
                self.assertTrue(cleaning.wait(3))
                old_id = speech.status()["taskId"]
                speech.cancel(old_id)
                self.assertEqual(speech.status()["stage"], "stopping")
                worker = speech._worker
                release.set()
                worker.join(3)
                self.assertEqual(speech.status()["stage"], "cancelled")
                self.assertEqual(speech._export_text("txt")[1], "你好\n")
                speech.record("zh")
                with self.assertRaisesRegex(ValueError, "已更换"):
                    speech.cancel(old_id)
                speech._close()
