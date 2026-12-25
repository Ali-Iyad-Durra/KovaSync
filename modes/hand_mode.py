"""Hand Tracking mode with a modular gesture-detection hook.

Only this module imports OpenCV, and OpenCV is imported lazily when the camera
worker starts. Frames are captured on a daemon thread and delivered to the UI
through a small bridge object, so switching modes or exiting never leaves a
blocked webcam read holding the process open.
"""

from __future__ import annotations

from dataclasses import dataclass
import threading
from typing import Protocol

from PySide6.QtCore import QObject, Signal

from core.config import AppConfig


@dataclass(frozen=True)
class GestureEvent:
    """Small data contract passed to ``on_gesture`` from the camera thread."""

    name: str
    confidence: float = 0.0
    payload: dict[str, object] | None = None


class GesturePipeline(Protocol):
    """Plugin interface for future MediaPipe/hand landmark implementations."""

    def process(self, frame: object) -> GestureEvent | None:
        """Inspect a frame and optionally return a gesture event."""


def on_gesture(event: GestureEvent) -> None:
    """Placeholder hook for the next phase.

    Plug finger-tracking and app-launch logic in here or pass ``gesture_pipeline``
    to ``CameraWorker``. Keeping this hook outside the UI means no view needs to
    change when gesture detection is added.
    """
    _ = event


class StubGesturePipeline:
    """No-op pipeline used until a gesture detector is connected."""

    def process(self, frame: object) -> GestureEvent | None:
        _ = frame
        return None


class _CameraSignals(QObject):
    frame_ready = Signal(object)
    status = Signal(str)
    error = Signal(str)


class CameraWorker:
    """Capture camera frames without blocking the UI or shutdown path.

    A daemon thread reads from OpenCV at the configured frame rate. The thread
    checks a stop event between short reads, and shutdown never waits indefinitely
    for a blocked webcam driver.
    """

    def __init__(
        self,
        config: AppConfig,
        gesture_pipeline: GesturePipeline | None = None,
        gesture_callback=on_gesture,
    ) -> None:
        self._config = config
        self._pipeline = gesture_pipeline or StubGesturePipeline()
        self._gesture_callback = gesture_callback
        self._running = True
        self._paused = False
        self._stop_event = threading.Event()
        self._signals = _CameraSignals()
        self._capture = None
        self._capture_lock = threading.Lock()
        self._thread: threading.Thread | None = None

    @property
    def frame_ready(self):
        return self._signals.frame_ready

    @property
    def status(self):
        return self._signals.status

    @property
    def error(self):
        return self._signals.error

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="kova-camera", daemon=True)
        self._thread.start()

    def request_stop(self) -> None:
        self._running = False
        self._stop_event.set()
        self._release_capture()

    def set_paused(self, paused: bool) -> None:
        self._paused = paused

    def stop(self, timeout_ms: int = 80) -> None:
        self.request_stop()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout_ms / 1000.0)

    def _release_capture(self) -> None:
        with self._capture_lock:
            capture = self._capture
            self._capture = None
        if capture is not None:
            try:
                capture.release()
            except Exception:
                pass

    def _run(self) -> None:
        capture = None
        try:
            try:
                import cv2  # type: ignore
            except ImportError as exc:
                self._signals.error.emit(f"OpenCV is not installed: {exc}")
                return
            capture = cv2.VideoCapture(self._config.camera_index)
            with self._capture_lock:
                if self._stop_event.is_set():
                    capture.release()
                    return
                self._capture = capture
            if not capture.isOpened():
                self._signals.error.emit("Camera unavailable.")
                return
            first_ok, first_frame = capture.read()
            if not first_ok or first_frame is None:
                self._signals.error.emit("Camera frame could not be read.")
                return
            if self._stop_event.is_set():
                return
            self._signals.status.emit("connected")
            self._process_frame(first_frame)
            self._signals.frame_ready.emit(first_frame)
            interval = 1.0 / max(1, self._config.camera_fps)
            while self._running and not self._stop_event.is_set():
                if self._paused:
                    self._stop_event.wait(0.05)
                    continue
                ok, frame = capture.read()
                if not ok or frame is None:
                    if not self._stop_event.is_set():
                        self._signals.error.emit("Camera frame could not be read.")
                    return
                if self._stop_event.is_set():
                    return
                self._process_frame(frame)
                self._signals.frame_ready.emit(frame)
                self._stop_event.wait(interval)
        finally:
            self._release_capture()

    def _process_frame(self, frame: object) -> None:
        try:
            event = self._pipeline.process(frame)
            if event is not None:
                self._gesture_callback(event)
        except Exception:
            # A gesture plugin must never take down the camera stream.
            pass
