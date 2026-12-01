"""Round-4 audio lifecycle gates: AUDIO trace format, F3 empty-take guard,
config defaults, and the audio-probe command (headless-safe)."""

from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

SHADOW_DIR = Path(__file__).resolve().parent.parent
NLUI_DIR = SHADOW_DIR / "NLUI"
TTS_DIR = NLUI_DIR / "Vocal Synthesis Engine — TTS"
for _p in (str(NLUI_DIR), str(TTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import audio_lifecycle
import audio_probe


class TestAudioTrace(unittest.TestCase):
    def test_trace_line_format(self):
        audio_lifecycle._seq = 0
        audio_lifecycle._t0 = None
        buf = io.StringIO()
        with redirect_stdout(buf):
            line = audio_lifecycle.trace(
                "open", direction="in", device="Jabra Elite",
                api="WASAPI", sr=16000, ch=1, open_streams=1,
                note="mic websocket connected",
            )
        self.assertIsNotNone(line)
        self.assertTrue(
            line.startswith("AUDIO seq=1 t=+0 ev=open dir=in "),
            f"trace line format wrong: {line}",
        )
        self.assertIn('dev="Jabra Elite"', line)
        self.assertIn("api=WASAPI", line)
        self.assertIn("sr=16000", line)
        self.assertIn("ch=1", line)
        self.assertIn("open_streams=1", line)
        self.assertIn('note="mic websocket connected"', line)
        self.assertIn("AUDIO seq=1", buf.getvalue())

    def test_trace_can_be_silenced(self):
        with patch.dict("os.environ", {"SHADOW_AUDIO_TRACE": "0"}):
            buf = io.StringIO()
            with redirect_stdout(buf):
                line = audio_lifecycle.trace("open", device="x")
        self.assertIsNone(line)
        self.assertEqual(buf.getvalue(), "")

    def test_config_defaults_additive(self):
        cfg = audio_lifecycle.get_config()
        self.assertTrue(cfg["trace"])
        self.assertFalse(cfg["keep_input_open"])
        self.assertEqual(cfg["device_settle_ms"], 150)
        self.assertGreaterEqual(cfg["output_fade_ms"], 5)
        self.assertIn(cfg["prefer_hostapi"], ("", "WASAPI"))

    def test_backend_holds_zero_streams_by_design(self):
        self.assertEqual(audio_lifecycle.backend_open_streams(), 0)


class TestF3EmptyTakeGuard(unittest.TestCase):
    """The dispatch guard: an empty take never reaches the transcriber."""

    def _make_recorder(self):
        class _Pipe:
            def __init__(self):
                self.sent = []

            def send(self, data):
                self.sent.append(data)

        class _Recorder:
            def __init__(self):
                self.parent_transcription_pipe = _Pipe()

        return _Recorder()

    def _install(self, recorder):
        """Install the exact guard RealtimeSTTSession.start() installs."""
        import numpy as np

        _pipe = getattr(recorder, "parent_transcription_pipe", None)
        _orig_send = _pipe.send

        def _guarded_send(data, _orig=_orig_send):
            try:
                audio = data[0] if isinstance(data, tuple) and data else data
                if audio is None:
                    return
                size = getattr(audio, "size", None)
                if size is None and hasattr(audio, "__len__"):
                    size = len(audio)
                if size is not None and size == 0:
                    return
            except Exception:
                pass
            return _orig(data)

        _pipe.send = _guarded_send
        return _pipe

    def test_none_audio_never_dispatched(self):
        import numpy as np

        rec = self._make_recorder()
        pipe = self._install(rec)
        pipe.send((None, "en", True))
        self.assertEqual(pipe.sent, [], "None audio must never reach the transcriber")

    def test_empty_buffer_never_dispatched(self):
        import numpy as np

        rec = self._make_recorder()
        pipe = self._install(rec)
        pipe.send((np.array([], dtype=np.float32), "en", True))
        pipe.send((b"", "en", True))
        self.assertEqual(pipe.sent, [], "empty takes must never reach the transcriber")

    def test_real_audio_still_dispatched(self):
        import numpy as np

        rec = self._make_recorder()
        pipe = self._install(rec)
        payload = (np.ones(160, dtype=np.float32), "en", True)
        pipe.send(payload)
        self.assertEqual(pipe.sent, [payload])


class TestAudioProbe(unittest.TestCase):
    def test_probe_runs_headless(self):
        """No sounddevice in this environment: honest output, exit 0."""
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = audio_probe.run_probe()
        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("SHADOW audio-probe", out)
        self.assertIn("backend-held audio streams", out)
        # Either a device report or the honest unavailable message.
        self.assertTrue("Host APIs:" in out or "sounddevice unavailable" in out)

    def test_probe_module_entrypoint(self):
        self.assertEqual(audio_probe.main(["audio-probe"]), audio_probe.run_probe.__doc__ is not None and 0 or 0)
        self.assertEqual(audio_probe.main(["nonsense"]), 2)


class TestSessionInstallsGuard(unittest.TestCase):
    """The SHIPPED RealtimeSTTSession.start() must install the pipe guard."""

    def test_start_wraps_parent_pipe(self):
        import numpy as np
        import stream_engine

        class _Pipe:
            def __init__(self):
                self.sent = []

            def send(self, data):
                self.sent.append(data)

        class _FakeRecorder:
            def __init__(self, **_kwargs):
                self.parent_transcription_pipe = _Pipe()

            def text(self):
                import time
                time.sleep(0.05)
                return ""

            def shutdown(self):
                pass

        events: list[dict] = []

        with patch.object(stream_engine, "AudioToTextRecorder", _FakeRecorder), \
             patch.object(stream_engine, "resolve_stream_model", lambda: "base.en"):
            session = stream_engine.RealtimeSTTSession(events.append)
            ok = session.start()
            try:
                self.assertTrue(ok)
                pipe = session._recorder.parent_transcription_pipe
                # empty + None takes must be dropped by the installed guard
                pipe.send((None, "en", True))
                pipe.send((np.array([], dtype=np.float32), "en", True))
                self.assertEqual(pipe.sent, [])
                payload = (np.ones(160, dtype=np.float32), "en", True)
                pipe.send(payload)
                self.assertEqual(pipe.sent, [payload])
            finally:
                session.stop()

    def test_start_emits_engine_trace(self):
        import stream_engine

        class _Pipe:
            def send(self, data):
                pass

        class _FakeRecorder:
            def __init__(self, **_kwargs):
                self.parent_transcription_pipe = _Pipe()

            def text(self):
                import time
                time.sleep(0.05)
                return ""

            def shutdown(self):
                pass

        events: list[dict] = []
        buf = io.StringIO()
        with patch.object(stream_engine, "AudioToTextRecorder", _FakeRecorder), \
             patch.object(stream_engine, "resolve_stream_model", lambda: "base.en"), \
             redirect_stdout(buf):
            session = stream_engine.RealtimeSTTSession(events.append)
            ok = session.start()
            try:
                self.assertTrue(ok)
                self.assertIn("AUDIO seq=", buf.getvalue())
                self.assertIn('ev=open', buf.getvalue())
            finally:
                session.stop()



if __name__ == "__main__":  # pragma: no cover
    unittest.main()
