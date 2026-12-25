"""Short local hardware smoke test for camera and microphone workers."""

from __future__ import annotations

from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QCoreApplication, QTimer

from core.config import AppConfig
from core.dispatcher import Dispatcher
from core.intent_engine import IntentEngine
from modes.hand_mode import CameraWorker
from modes.voice_mode import MicrophoneWorker


def main() -> int:
    app = QCoreApplication(sys.argv)
    config = AppConfig.load(ROOT / "config.json")
    results = {"camera": False, "microphone": False, "errors": []}

    camera = CameraWorker(config)
    camera.frame_ready.connect(lambda _frame: results.__setitem__("camera", True))
    camera.status.connect(lambda status: print("camera status:", status))
    camera.error.connect(lambda msg: results["errors"].append(f"camera: {msg}"))
    camera.start()

    dispatcher = Dispatcher()
    engine = IntentEngine()
    microphone = MicrophoneWorker(config, engine, dispatcher)
    microphone.status.connect(lambda status: results.__setitem__("microphone", True) if status == "listening" else None)
    microphone.error.connect(lambda msg: results["errors"].append(f"voice: {msg}"))
    microphone.start()

    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(app.quit)
    timer.start(6000)
    app.exec()

    camera.request_stop()
    camera.stop()
    microphone.request_stop()
    microphone.stop()
    app.processEvents()

    print("camera frame:", results["camera"])
    print("microphone listening:", results["microphone"])
    print("errors:", results["errors"])
    return 0 if results["camera"] and results["microphone"] and not results["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
