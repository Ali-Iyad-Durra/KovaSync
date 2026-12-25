"""Offscreen UI smoke check for Kova Sync (run manually)."""

from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from core.config import AppConfig
from ui.main_window import MainWindow
from ui.styles import APP_STYLESHEET


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Kova Sync")
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(APP_STYLESHEET)
    window = MainWindow(AppConfig.load(), auto_scan=False)
    window.show()
    app.processEvents()

    checks: list[tuple[str, bool]] = []
    checks.append(("landing visible", window.stack.currentWidget() is window.landing_page))
    checks.append(("english title", window.landing_page.hand_card.title_label.text() == "Hand Tracking"))
    checks.append(("english voice card", window.landing_page.voice_card.title_label.text() == "Voice Tracking"))
    checks.append(("footer", window.footer.label.text() == "Codeshift Studio"))

    window._apply_locale("ar")
    app.processEvents()
    checks.append(("arabic rtl", window.layoutDirection() == Qt.LayoutDirection.RightToLeft))
    checks.append(("arabic hand label", window.landing_page.hand_card.title_label.text() == "تتبع اليد"))
    checks.append(("arabic back label", "رجوع" in window.hand_page.back_button.text()))

    window._apply_locale("fr")
    app.processEvents()
    checks.append(("french tagline", "mouvement" in window.landing_page.tagline.text().lower()))
    checks.append(("ltr restored", window.layoutDirection() == Qt.LayoutDirection.LeftToRight))

    # Mode switching without camera/mic hardware should show graceful errors.
    window.start_mode("hand")
    app.processEvents()
    window._release_worker()
    app.processEvents()
    checks.append(("hand page opens", window.stack.currentWidget() is window.hand_page))

    window.start_mode("voice")
    app.processEvents()
    window._release_worker()
    app.processEvents()
    checks.append(("voice page opens", window.stack.currentWidget() is window.voice_page))
    checks.append(("voice has rescan button", window.voice_page.rescan_button.text() != ""))
    checks.append(("engine has built-ins", window.engine.resolve("open youtube").matched))

    # Simulate a voice event with an ambiguous resolution and render candidates.
    from core.intent_engine import Candidate, ParsedIntent, Resolution
    from core.dispatcher import DispatchResult

    resolution = Resolution(
        status="ambiguous",
        intent=ParsedIntent(raw="open spo", target="spo"),
        candidates=(
            Candidate(0.8, "Spotify", "app", "spotify.exe"),
            Candidate(0.77, "Spotify Web", "url", "https://open.spotify.com", url="https://open.spotify.com"),
        ),
        message="Did you mean one of these?",
    )

    class _FakeEvent:
        phrase = "open spo"
        result = DispatchResult(candidate=None, dispatched=False, confidence=0.8, message="Did you mean one of these?")

    _FakeEvent.resolution = resolution

    window._on_voice_event(_FakeEvent())
    app.processEvents()
    checks.append(("candidate buttons shown", len(window.voice_page._candidate_buttons) == 2))
    window.voice_page.set_candidates(())
    app.processEvents()

    window.go_home()
    app.processEvents()
    checks.append(("home returns", window.stack.currentWidget() is window.landing_page))
    checks.append(("worker released", window._worker is None))

    # Settings view opens from the tray action / shortcut and returns home.
    window.open_settings()
    app.processEvents()
    checks.append(("settings opens", window.stack.currentWidget() is window.settings_page))
    checks.append(("settings controls", window.settings_page.camera_fps_combo.count() == 4))
    window.settings_page.back_button.click()
    app.processEvents()
    checks.append(("settings back", window.stack.currentWidget() is window.landing_page))

    window._quitting = True
    window._shutdown()
    window.close()
    app.processEvents()

    failed = [name for name, ok in checks if not ok]
    for name, ok in checks:
        print(("PASS" if ok else "FAIL"), name)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
