"""Voice Tracking mode with a non-blocking, instantly stoppable mic thread.

Audio is captured with ``sounddevice`` in small blocks and passed to
SpeechRecognition's ``AudioData`` once a simple energy-based voice activity
detector sees a phrase. This avoids PyAudio and lets the worker stop promptly
when the user switches modes or exits.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import queue
import threading
from typing import Callable

from core.config import AppConfig
from core.dispatcher import DispatchResult, Dispatcher, DispatchError
from core.intent_engine import IntentEngine, Resolution


@dataclass(frozen=True)
class VoiceEvent:
    """Recognized phrase, its resolution, and the execution outcome."""

    phrase: str
    result: DispatchResult
    resolution: Resolution | None = None


class MicrophoneWorker:
    """Listen for microphone phrases on a QThread and resolve/execute intents."""

    SAMPLE_RATE = 16_000
    BLOCK_SIZE = 800  # 50 ms
    SILENCE_BLOCKS_TO_END = 10  # 500 ms
    PRE_ROLL_BLOCKS = 6

    def __init__(
        self,
        config: AppConfig,
        engine: IntentEngine,
        dispatcher: Dispatcher,
        on_result: Callable[[VoiceEvent], None] | None = None,
    ) -> None:
        from PySide6.QtCore import QThread, Signal

        class _Thread(QThread):
            status = Signal(str)
            phrase_recognized = Signal(object)
            error = Signal(str)

        self._thread = _Thread()
        self._config = config
        self._speech_language = config.speech_language
        self._engine = engine
        self._dispatcher = dispatcher
        self._on_result = on_result
        self._running = True
        self._paused = False
        self._stop_event = threading.Event()
        self._blocks: "queue.Queue[bytes]" = queue.Queue(maxsize=64)
        self._stream_lock = threading.Lock()
        self._stream = None

    @property
    def status(self):
        return self._thread.status

    @property
    def phrase_recognized(self):
        return self._thread.phrase_recognized

    @property
    def error(self):
        return self._thread.error

    @property
    def speech_language(self) -> str:
        return self._speech_language

    def set_language(self, language: str) -> None:
        """Update the recognizer language for subsequent phrases (thread-safe)."""
        value = str(language or "").strip()
        if value:
            self._speech_language = value

    def start(self) -> None:
        self._thread.run = self._run
        self._thread.start()

    def request_stop(self) -> None:
        self._running = False
        self._stop_event.set()
        with self._stream_lock:
            stream = self._stream
        if stream is not None:
            try:
                stream.abort()
            except Exception:
                pass
        self._drain_queue()

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        if paused:
            self._drain_queue()

    def stop(self, timeout_ms: int = 3000) -> None:
        self._running = False
        self._stop_event.set()
        with self._stream_lock:
            stream = self._stream
        if stream is not None:
            try:
                stream.abort()
            except Exception:
                pass
        self._drain_queue()
        if self._thread.isRunning():
            self._thread.wait(timeout_ms)
        if self._thread.isRunning():
            # Last-resort guard so switching modes never leaves a live mic thread.
            self._thread.terminate()
            self._thread.wait(500)

    def _drain_queue(self) -> None:
        while True:
            try:
                self._blocks.get_nowait()
            except queue.Empty:
                break

    def _run(self) -> None:
        try:
            import numpy as np  # type: ignore
            import sounddevice as sd  # type: ignore
            import speech_recognition as sr  # type: ignore
        except ImportError:
            self._thread.error.emit("dependencies")
            return

        def callback(indata, frames, time_info, status) -> None:
            _ = frames, time_info, status
            if not self._running or self._paused:
                return
            try:
                self._blocks.put_nowait(bytes(indata))
            except queue.Full:
                # Drop audio rather than blocking PortAudio's callback thread.
                pass

        try:
            stream = sd.InputStream(
                samplerate=self.SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=self.BLOCK_SIZE,
                callback=callback,
            )
        except (OSError, ValueError, sd.PortAudioError):
            self._thread.error.emit("microphone")
            return

        with self._stream_lock:
            self._stream = stream
        recognizer = sr.Recognizer()
        recognizer.operation_timeout = 4.0

        try:
            stream.start()
            # Brief ambient calibration before announcing that we are listening.
            ambient = self._calibrate_noise(np)
            threshold = max(320.0, ambient * 2.4 + 120.0)
            self._thread.status.emit("listening")

            in_speech = False
            speech: list[bytes] = []
            pre_roll: deque[bytes] = deque(maxlen=self.PRE_ROLL_BLOCKS)
            silence_blocks = 0
            max_blocks = max(1, int(self._config.speech_phrase_time_limit / 0.05))

            while self._running:
                if self._paused:
                    in_speech = False
                    speech.clear()
                    pre_roll.clear()
                    silence_blocks = 0
                    self._thread.msleep(60)
                    continue
                try:
                    block = self._blocks.get(timeout=0.12)
                except queue.Empty:
                    continue
                if not self._running:
                    break

                samples = np.frombuffer(block, dtype=np.int16).astype(np.float32)
                rms = float(np.sqrt(np.mean(np.square(samples)))) if samples.size else 0.0
                is_voice = rms > threshold

                if not in_speech:
                    pre_roll.append(block)
                    if not is_voice:
                        continue
                    in_speech = True
                    speech = list(pre_roll)
                    pre_roll.clear()
                    silence_blocks = 0
                    self._thread.status.emit("hearing")
                    continue

                speech.append(block)
                silence_blocks = 0 if is_voice else silence_blocks + 1
                if silence_blocks < self.SILENCE_BLOCKS_TO_END and len(speech) < max_blocks:
                    continue

                # Finalize the phrase.
                in_speech = False
                silence_blocks = 0
                audio_bytes = b"".join(speech)
                speech.clear()
                if len(audio_bytes) < self.SAMPLE_RATE * 2 * 0.2:
                    continue

                self._thread.status.emit("thinking")
                audio = sr.AudioData(audio_bytes, self.SAMPLE_RATE, 2)
                try:
                    phrase = recognizer.recognize_google(
                        audio,
                        language=self._speech_language,
                    )
                except sr.UnknownValueError:
                    self._thread.status.emit("listening")
                    continue
                except sr.RequestError:
                    self._thread.error.emit("speech")
                    self._thread.status.emit("listening")
                    continue

                if not self._running:
                    break
                if not isinstance(phrase, str) or not phrase.strip():
                    self._thread.status.emit("listening")
                    continue

                resolution = self._engine.resolve(phrase)
                result = self._dispatcher.execute_resolution(resolution)
                event = VoiceEvent(phrase=phrase.strip(), result=result, resolution=resolution)
                self._thread.phrase_recognized.emit(event)
                if self._on_result:
                    self._on_result(event)
                self._thread.status.emit("listening")
        except (OSError, ValueError, sd.PortAudioError):
            if self._running:
                self._thread.error.emit("microphone")
        finally:
            with self._stream_lock:
                self._stream = None
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass

    def _calibrate_noise(self, np) -> float:
        """Average ambient RMS over a few blocks before speech detection."""
        levels: list[float] = []
        for _ in range(10):
            if not self._running or self._stop_event.is_set():
                break
            try:
                block = self._blocks.get(timeout=0.12)
            except queue.Empty:
                continue
            if self._stop_event.is_set():
                break
            samples = np.frombuffer(block, dtype=np.int16).astype(np.float32)
            if samples.size:
                levels.append(float(np.sqrt(np.mean(np.square(samples)))))
        self._drain_queue()
        return (sum(levels) / len(levels)) if levels else 0.0
