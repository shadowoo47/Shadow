"""Gemini Live STT: streaming mic transcription through Google's Live API.

The microphone is captured with ``sounddevice`` and the 16 kHz PCM frames are
pushed into a Gemini Live session over the websocket that the ``google-genai``
SDK maintains. Google's endpoint detection decides when an utterance is over;
interim transcripts surface as ``partial`` events and the settled text arrives
as ``final``. The API key is reused from the TTS side of the house
(``providers.gemini.api_key`` in ``tts_config.json``).

The retired ``gemini-2.0-flash-exp`` model is replaced by the current live
model; the name can be overridden in config without touching this file.
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from pathlib import Path
from typing import Any, Callable

SAMPLE_RATE = 16_000
BLOCK_FRAMES = 1_600  # 100 ms per chunk, the sweet spot for live blobs.
PCM_MIME = "audio/pcm;rate=16000"
DEFAULT_LIVE_MODEL = "gemini-live-2.5-flash-preview"


def _ensure_tts_path() -> None:
    """Put the TTS engine folder on ``sys.path`` so ``tts_config`` resolves.

    The STT module reuses the shared config file, but its folder name is not
    a legal package name, so the path has to be injected the same way the TTS
    engine does it in ``engine_paths.py``.
    """

    tts_dir = Path(__file__).resolve().parent.parent.parent / "Vocal Synthesis Engine — TTS"
    entry = str(tts_dir)
    if tts_dir.is_dir() and entry not in sys.path:
        sys.path.insert(0, entry)


class GeminiSTTProvider:
    provider_id = "gemini-stt"
    label = "Gemini Live"
    command = "/gemini-stt"

    def __init__(self) -> None:
        # All heavy state is created in prepare(); construction stays free of
        # I/O, network, and third-party imports.
        self._prepared = False
        self._ready = False
        self._error: str | None = None
        self._model = DEFAULT_LIVE_MODEL
        self._device: int | None = None
        self._client: Any = None

        # Runtime state for the streaming session.
        self._running = False
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._async_stop: asyncio.Event | None = None
        self._stop_event = threading.Event()
        self._on_event: Callable[[str, str], None] | None = None

        # Optional UI-facing callback fired alongside the on_event bridge.
        self.on_transcription_update: Callable[[str, str], None] | None = None

    # -- lifecycle ----------------------------------------------------------

    def prepare(self) -> None:
        """Load config, check dependencies, and build the API client once."""

        if self._prepared:
            return
        self._prepared = True
        try:
            self._prepare_inner()
        except Exception as error:  # defensive: prepare must never raise
            self._error = f"Gemini Live setup failed: {error}"

    def _prepare_inner(self) -> None:
        _ensure_tts_path()
        from tts_config import CONFIG_PATH

        config = json.loads(Path(CONFIG_PATH).read_text(encoding="utf-8"))
        providers = config.get("providers") if isinstance(config, dict) else None
        providers = providers if isinstance(providers, dict) else {}
        gemini_cfg = providers.get("gemini")
        gemini_cfg = gemini_cfg if isinstance(gemini_cfg, dict) else {}
        stt_cfg = providers.get(self.provider_id)
        stt_cfg = stt_cfg if isinstance(stt_cfg, dict) else {}

        import app_config

        api_key = app_config.provider_key("gemini")
        if not api_key:
            self._error = "No Gemini API key; set GEMINI_API_KEY in Power Up or .env.local."
            return

        self._model = (
            str(stt_cfg.get("model") or "").strip()
            or str(gemini_cfg.get("stt_model") or "").strip()
            or DEFAULT_LIVE_MODEL
        )

        device_raw = stt_cfg.get("input_device")
        if isinstance(device_raw, int) and not isinstance(device_raw, bool):
            self._device = device_raw
        elif isinstance(device_raw, str) and device_raw.strip().lstrip("-").isdigit():
            self._device = int(device_raw.strip())

        try:
            import sounddevice  # noqa: F401  -- presence check only
        except ImportError:
            self._error = "sounddevice is not installed, so the microphone cannot be captured."
            return

        try:
            from google import genai
        except ImportError:
            self._error = (
                "google-genai is not installed, so the Gemini Live API cannot be reached. "
                "Install it with: pip install google-genai"
            )
            return

        self._client = genai.Client(api_key=api_key)
        self._ready = True

    @property
    def is_ready(self) -> bool:
        return self._ready and self._error is None

    def missing_requirement(self) -> str | None:
        self.prepare()
        if self.is_ready:
            return None
        return self._error or "Gemini Live is not ready."

    # -- streaming ----------------------------------------------------------

    def start(self, on_event: Callable[[str, str], None]) -> None:
        """Open the mic and a Live session; events fire from a worker thread."""

        try:
            self.prepare()
        except Exception:
            pass
        if not self.is_ready or self._running:
            return
        self._stop_event.clear()
        self._on_event = on_event
        self._running = True
        self._thread = threading.Thread(target=self._run, name="gemini-live-stt", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Signal the session to end and join the worker; safe to call twice."""

        self._stop_event.set()
        loop = self._loop
        async_stop = self._async_stop
        if loop is not None and async_stop is not None:
            try:
                loop.call_soon_threadsafe(async_stop.set)
            except Exception:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=10.0)
        self._running = False
        self._thread = None
        self._on_event = None

    def _run(self) -> None:
        """Worker-thread entry point; owns its own asyncio loop."""

        try:
            asyncio.run(self._session())
        except Exception:
            pass  # never let an exception escape into the threading runtime
        finally:
            self._running = False

    async def _session(self) -> None:
        """Connect, stream mic audio, and surface transcriptions until stopped."""

        from google.genai import types

        client = self._client
        stop_event = self._stop_event
        loop = asyncio.get_running_loop()
        self._loop = loop
        self._async_stop = asyncio.Event()

        config = types.LiveConnectConfig(
            response_modalities=[types.Modality.TEXT],
            input_audio_transcription=types.AudioTranscriptionConfig(),
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(),
            ),
        )

        chunks: asyncio.Queue[bytes] = asyncio.Queue()

        def on_audio(indata: Any, frames: int, time_info: Any, status: Any) -> None:
            # Runs on PortAudio's C thread: enqueue only, never process here.
            if status or stop_event.is_set():
                return
            loop.call_soon_threadsafe(chunks.put_nowait, bytes(indata))

        import sounddevice as sd

        stream: Any = None
        try:
            stream = sd.RawInputStream(
                samplerate=SAMPLE_RATE,
                blocksize=BLOCK_FRAMES,
                channels=1,
                dtype="int16",
                device=self._device,
                callback=on_audio,
            )
            async with client.aio.live.connect(model=self._model, config=config) as session:
                stream.start()

                async def pump() -> None:
                    # Feed queued mic chunks into the websocket as PCM blobs.
                    while not stop_event.is_set():
                        try:
                            data = await asyncio.wait_for(chunks.get(), timeout=0.5)
                        except asyncio.TimeoutError:
                            continue
                        await session.send_realtime_input(
                            audio=types.Blob(data=data, mime_type=PCM_MIME),
                        )

                async def listen() -> None:
                    # Turn server messages into partial/final events.
                    async for message in session.receive():
                        if message.go_away:
                            return  # session expired; end quietly
                        content = message.server_content
                        if content is None:
                            continue
                        interim = content.interim_input_transcription
                        if interim is not None and interim.text:
                            self._emit("partial", interim.text)
                        settled = content.input_transcription
                        if settled is not None and settled.text:
                            self._emit("final", settled.text)

                pump_task = asyncio.create_task(pump())
                listen_task = asyncio.create_task(listen())
                stop_waiter = asyncio.create_task(self._async_stop.wait())

                await asyncio.wait(
                    {pump_task, listen_task, stop_waiter},
                    return_when=asyncio.FIRST_COMPLETED,
                )

                for task in (pump_task, listen_task, stop_waiter):
                    if not task.done():
                        task.cancel()
                for task in (pump_task, listen_task, stop_waiter):
                    try:
                        await task
                    except BaseException:
                        pass
        except Exception:
            # A failed connect or a dropped websocket ends the session quietly;
            # start() never raises and the UI simply stops receiving events.
            pass
        finally:
            if stream is not None:
                try:
                    stream.stop()
                except Exception:
                    pass
                try:
                    stream.close()
                except Exception:
                    pass
            self._loop = None
            self._async_stop = None

    def _emit(self, kind: str, text: str) -> None:
        """Forward one transcript event to both callbacks, swallowing errors."""

        text = text.strip()
        if not text:
            return
        for callback in (self._on_event, self.on_transcription_update):
            if callback is None:
                continue
            try:
                callback(kind, text)
            except Exception:
                pass