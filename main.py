"""Kova Sync entry point. Developed by Codeshift Studio."""

from __future__ import annotations

import logging
import sys


def main() -> int:
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
    except ImportError as exc:
        print(
            "Kova Sync needs PySide6 to run. Install it with:\n"
            "    python -m pip install -r requirements.txt\n"
            f"Details: {exc}",
            file=sys.stderr,
        )
        return 1

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    from core.config import AppConfig
    from locales.translations import translate
    from ui.main_window import MainWindow
    from ui.styles import APP_STYLESHEET

    try:
        config = AppConfig.load()
    except ValueError as exc:
        app = QApplication(sys.argv)
        QMessageBox.critical(None, "Kova Sync", str(exc))
        return 1

    app = QApplication(sys.argv)
    app.setApplicationName("Kova Sync")
    app.setOrganizationName("Codeshift Studio")
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(APP_STYLESHEET)

    window = MainWindow(config)
    if config.start_in_tray and window.tray.isVisible():
        window.hide()
        window.tray.showMessage(
            translate("en", "app_name"),
            translate("en", "tray_tip"),
            window.tray.icon(),
            2500,
        )
    else:
        window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
