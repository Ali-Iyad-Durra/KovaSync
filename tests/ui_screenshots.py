"""Capture offscreen screenshots for visual inspection."""

from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication
from core.config import AppConfig
from ui.main_window import MainWindow
from ui.styles import APP_STYLESHEET


def main() -> int:
    out = Path(__file__).resolve().parent / "screenshots"
    out.mkdir(exist_ok=True)
    app = QApplication(sys.argv)
    # The offscreen Qt platform does not populate the Windows font database.
    for font_name in ("segoeui.ttf", "segoeuib.ttf", "segoeuisl.ttf", "seguisb.ttf"):
        font_path = Path(r"C:\Windows\Fonts") / font_name
        if font_path.exists():
            QFontDatabase.addApplicationFont(str(font_path))
    app.setApplicationName("Kova Sync")
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(APP_STYLESHEET)
    window = MainWindow(AppConfig.load(), auto_scan=False)
    window.resize(1000, 720)
    window.show()
    for _ in range(5):
        app.processEvents()
    window.grab().save(str(out / "landing_en.png"))

    window._apply_locale("ar")
    for _ in range(5):
        app.processEvents()
    window.grab().save(str(out / "landing_ar.png"))

    window._apply_locale("en")
    window.hand_page.set_state("connected")
    window.stack.setCurrentWidget(window.hand_page)
    for _ in range(5):
        app.processEvents()
    window.grab().save(str(out / "hand_en.png"))

    window.voice_page.set_state("listening")
    window.voice_page.set_recognition("open browser", "Command launched: Open Browser")
    window.stack.setCurrentWidget(window.voice_page)
    for _ in range(5):
        app.processEvents()
    window.grab().save(str(out / "voice_en.png"))

    window._quitting = True
    window._shutdown()
    window.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
