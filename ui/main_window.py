"""Main application window, mode orchestration, localization, and system tray."""

from __future__ import annotations

from dataclasses import replace
import logging
import os
import sys

from PySide6.QtCore import QEvent, QObject, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QLinearGradient, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QMenu,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
)

from core.app_indexer import AppIndex
from core.config import AppConfig
from core.dispatcher import Dispatcher
from core.intent_engine import IntentEngine, Resolution
from core.llm_router import GeminiRouter
from locales.translations import LOCALES, locale_meta, translate
from modes.hand_mode import CameraWorker
from modes.voice_mode import MicrophoneWorker
from ui.components import Footer, TopBar
from ui import dynamic_island as island_module
from ui.dynamic_island import DynamicIsland
from ui.hand_page import HandPage
from ui.landing_page import LandingPage
from ui.settings_page import SettingsPage
from ui.styles import APP_STYLESHEET, Backdrop
from ui.voice_page import VoicePage

LOGGER = logging.getLogger("kova_sync.ui")

# Track detached scan threads that outlived the window (e.g. app exit during a
# slow Start Menu/PowerShell scan) so Qt never destroys a running QThread.
_DETACHED_SCAN_THREADS: set = set()


def _auto_scan_allowed() -> bool:
    """Skip the implicit cold-start scan under unit tests or when disabled."""
    if os.environ.get("KOVA_DISABLE_AUTO_SCAN"):
        return False
    return "unittest" not in sys.modules


class _IndexScanWorker(QObject):
    """Run ``AppIndex.refresh()`` off the UI thread."""

    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, index: AppIndex) -> None:
        super().__init__()
        self._index = index

    def run(self) -> None:
        try:
            apps = self._index.refresh()
        except Exception as exc:  # pragma: no cover - defensive
            self.failed.emit(str(exc))
            return
        self.finished.emit(list(apps))


class MainWindow(QMainWindow):
    """Kova Sync shell: landing page, isolated mode pages, and tray controls."""

    def __init__(self, config: AppConfig, *, auto_scan: bool | None = None) -> None:
        super().__init__()
        self.config = config
        # Cache-only load: never scan synchronously on the UI thread. A cold
        # start (empty cache on Windows) is built in the background below.
        self.app_index = AppIndex.load_or_build(build=False)
        self.dispatcher = Dispatcher(allow_shell_commands=config.allow_shell_commands)
        # Online routing is strictly opt-in: offline is the default and the
        # router is never invoked unless routing_mode == "online".
        self.router = GeminiRouter(config.gemini_api_key, model=config.gemini_model)
        self.engine = IntentEngine(
            self.app_index.apps,
            aliases=config.aliases,
            overrides=config.overrides,
            live_window_matcher=self._match_live_window,
            routing_mode=config.routing_mode,
            router=self.router,
        )
        # Live context is only collected in online mode; offline stays zero-work.
        self.engine.context_provider = self._live_context_for_router
        self._last_resolution: Resolution | None = None
        self._last_routing_source: str = "local"
        self._locale = self._normalize_locale(config.ui_language)
        self._active_mode: str | None = None
        self._paused = False
        self._worker: CameraWorker | MicrophoneWorker | None = None
        self._quitting = False
        self._tray_notice_shown = False
        self._scan_thread: QThread | None = None
        self._scan_worker: _IndexScanWorker | None = None
        self._scan_reason = ""
        self._auto_scan = _auto_scan_allowed() if auto_scan is None else bool(auto_scan)

        self.setWindowTitle("Kova Sync")
        self.setWindowIcon(self._build_icon())
        self.resize(1000, 720)
        self.setMinimumSize(820, 620)
        self.setStyleSheet(APP_STYLESHEET)

        root = Backdrop()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.top_bar = TopBar(self._on_language_selected, self.open_settings)
        root_layout.addWidget(self.top_bar)

        self.stack = QStackedWidget()
        root_layout.addWidget(self.stack, 1)

        self.landing_page = LandingPage()
        self.landing_page.mode_selected.connect(self.start_mode)
        self.stack.addWidget(self.landing_page)

        self.hand_page = HandPage()
        self.hand_page.back_requested.connect(self.go_home)
        self.hand_page.pause_toggled.connect(self.toggle_pause)
        self.stack.addWidget(self.hand_page)

        self.voice_page = VoicePage()
        self.voice_page.back_requested.connect(self.go_home)
        self.voice_page.pause_toggled.connect(self.toggle_pause)
        self.voice_page.rescan_requested.connect(self.rescan_apps)
        self.voice_page.candidate_selected.connect(self._choose_candidate)
        self.stack.addWidget(self.voice_page)

        self.settings_page = SettingsPage()
        self.settings_page.back_requested.connect(self.go_home)
        self.settings_page.camera_index_changed.connect(self._on_settings_camera_index)
        self.settings_page.camera_fps_changed.connect(self._on_settings_camera_fps)
        self.settings_page.speech_language_changed.connect(self._on_settings_speech_language)
        self.settings_page.allow_shell_changed.connect(self._on_settings_allow_shell)
        self.settings_page.start_in_tray_changed.connect(self._on_settings_start_in_tray)
        self.settings_page.routing_mode_changed.connect(self._on_settings_routing_mode)
        self.settings_page.gemini_api_key_changed.connect(self._on_settings_gemini_key)
        self.settings_page.gemini_model_changed.connect(self._on_settings_gemini_model)
        self.settings_page.test_connection_requested.connect(self._on_test_connection)
        self.settings_page.locale_changed.connect(self._on_language_selected)
        self.stack.addWidget(self.settings_page)

        self.footer = Footer()
        root_layout.addWidget(self.footer)

        self._build_tray()
        self._island: DynamicIsland | None = None
        self._island_visible = False
        self._init_dynamic_island()
        # AppConfig.load() already synchronized speech_language when a saved
        # UI locale exists; this initial pass must not override a manually
        # configured voice.language when no locale was ever persisted.
        self._apply_locale(self._locale, sync_speech=False)
        self.settings_page.sync_from_config(self.config)
        self._refresh_routing_badge()
        self.voice_page.set_catalog_info(len(self.app_index.apps), bool(self.app_index.apps))
        self.stack.setCurrentWidget(self.landing_page)

        # Ctrl+, opens the Settings view without touching mode hardware.
        self._settings_shortcut = QShortcut(QKeySequence("Ctrl+,"), self)
        self._settings_shortcut.activated.connect(self.open_settings)

        # Poll the tray menu label so Pause/Resume always reflects current state.
        self._tray_timer = QTimer(self)
        self._tray_timer.setInterval(500)
        self._tray_timer.timeout.connect(self._refresh_tray_menu)
        self._tray_timer.start()

        # Cold start: if the cache was empty, build it off the UI thread.
        if self._auto_scan and self.app_index.needs_build():
            self._start_background_scan()

    # ------------------------------------------------------------- island
    def _init_dynamic_island(self) -> None:
        """Create the singleton island and wire its signals once."""
        try:
            island = DynamicIsland.instance()
        except Exception:
            self._island = None
            return
        island.restore_requested.connect(self.restore_from_tray)
        island.pause_toggled.connect(self.toggle_pause)
        self._island = island

    def _show_island(self) -> None:
        if self._island is None:
            return
        state = self._island_state_for_voice()
        self._island_visible = True
        self._island.show_island(state)
        self._refresh_routing_badge()

    def _reason_text(self, code: str) -> str:
        """Localized concise non-sensitive reason for a routing error code."""
        value = str(code or "").strip().casefold()
        if not value:
            value = "unverified"
        key = f"reason_{value}"
        text = translate(self._locale, key)
        if text == key:
            # Unknown code: keep the raw code (never a key/URL) as a fallback.
            return value
        return text

    def _routing_badge_text(self) -> str:
        """Localized badge text for the current routing status."""
        status = self.router.status(self.engine.routing_mode)
        if status.state == "offline":
            return translate(self._locale, "routing_badge_offline")
        if status.state == "online":
            return translate(self._locale, "routing_badge_online")
        reason = self._reason_text(status.reason or "unverified")
        return translate(self._locale, "routing_badge_fallback", reason=reason)

    def _refresh_routing_badge(self) -> None:
        if self._island is None:
            return
        try:
            self._island.set_routing_badge(self._routing_badge_text())
        except Exception:
            pass

    def _routing_source_text(self, resolution: Resolution | None) -> str:
        """Human-readable routing source for one resolution (local/gemini/fallback)."""
        if resolution is None:
            return "local"
        source = str(getattr(resolution, "routing_source", "local") or "local")
        note = str(getattr(resolution, "note", "") or "")
        if source == "online":
            return "gemini"
        if note:
            return f"local ({self._reason_text(note)})"
        return "local"

    def _hide_island(self) -> None:
        if self._island is None:
            return
        self._island_visible = False
        self._island.hide_island()

    def _island_state_for_voice(self) -> str:
        if self._active_mode != "voice":
            return island_module.PAUSED if self._paused else island_module.LISTENING
        return island_module.PAUSED if self._paused else island_module.LISTENING

    def _island_set(self, state: str, text: str = "", detail: str = "") -> None:
        if self._island is not None and self._island_visible:
            self._island.set_state(state, text, detail)

    def _on_island_minimize(self) -> None:
        """Minimize: keep the app in the tray and show the island."""
        self.showMinimized()
        self._show_island()

    # ------------------------------------------------------------------ icons
    @staticmethod
    def _build_icon() -> QIcon:
        pixmap = QPixmap(128, 128)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        gradient = QLinearGradient(0, 0, 128, 128)
        gradient.setColorAt(0.0, QColor("#8B93FF"))
        gradient.setColorAt(1.0, QColor("#5DD6E8"))
        painter.setBrush(gradient)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(8, 8, 112, 112, 30, 30)
        painter.setPen(QColor("#0B0D13"))
        font = painter.font()
        font.setPointSize(52)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "K")
        painter.end()
        return QIcon(pixmap)

    # --------------------------------------------------------------- tray
    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip("Kova Sync")
        self.tray_menu = QMenu()
        self.tray_menu.setStyleSheet(APP_STYLESHEET)

        self.action_restore = QAction(self)
        self.action_restore.triggered.connect(self.restore_from_tray)
        self.tray_menu.addAction(self.action_restore)

        self.action_pause = QAction(self)
        self.action_pause.triggered.connect(self.toggle_pause)
        self.tray_menu.addAction(self.action_pause)

        self.tray_menu.addSeparator()

        self.action_hand = QAction(self)
        self.action_hand.triggered.connect(lambda: self._tray_select_mode("hand"))
        self.tray_menu.addAction(self.action_hand)

        self.action_voice = QAction(self)
        self.action_voice.triggered.connect(lambda: self._tray_select_mode("voice"))
        self.tray_menu.addAction(self.action_voice)

        self.action_home = QAction(self)
        self.action_home.triggered.connect(self._tray_go_home)
        self.tray_menu.addAction(self.action_home)

        self.action_settings = QAction(self)
        self.action_settings.triggered.connect(self._tray_open_settings)
        self.tray_menu.addAction(self.action_settings)

        self.tray_menu.addSeparator()

        self.action_exit = QAction(self)
        self.action_exit.triggered.connect(self.exit_app)
        self.tray_menu.addAction(self.action_exit)

        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self._on_tray_activated)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.restore_from_tray()

    def _refresh_tray_menu(self) -> None:
        paused = self._paused
        self.action_pause.setText(
            translate(self._locale, "tray_resume" if paused else "tray_pause")
        )
        self.action_pause.setEnabled(self._active_mode is not None)
        self.action_home.setEnabled(self._active_mode is not None)

    def _update_tray_texts(self) -> None:
        self.tray.setToolTip(translate(self._locale, "app_name"))
        self.action_restore.setText(translate(self._locale, "tray_restore"))
        self.action_hand.setText(translate(self._locale, "tray_mode_hand"))
        self.action_voice.setText(translate(self._locale, "tray_mode_voice"))
        self.action_home.setText(translate(self._locale, "tray_home"))
        self.action_settings.setText(translate(self._locale, "settings_title"))
        self.action_exit.setText(translate(self._locale, "tray_exit"))
        self._refresh_tray_menu()

    def restore_from_tray(self) -> None:
        self._hide_island()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _tray_select_mode(self, mode: str) -> None:
        self.restore_from_tray()
        if self._active_mode != mode:
            self.start_mode(mode)

    def _tray_go_home(self) -> None:
        self.restore_from_tray()
        self.go_home()

    def _tray_open_settings(self) -> None:
        self.restore_from_tray()
        self.open_settings()

    def open_settings(self) -> None:
        """Show the Settings view (releases any active mode hardware first)."""
        self._release_worker()
        self._active_mode = None
        self._paused = False
        self._hide_island()
        self.settings_page.retranslate(self._locale)
        self.settings_page.sync_from_config(self.config)
        self.stack.setCurrentWidget(self.settings_page)
        self._refresh_tray_menu()

    # ------------------------------------------------------------- settings
    def _persist_settings(self) -> None:
        try:
            self.config.save()
        except (OSError, ValueError) as exc:
            LOGGER.warning("Could not save settings: %s", exc)
            self.settings_page.set_status("failed")
            return
        self.settings_page.set_status("saved")

    def _on_settings_camera_index(self, value: int) -> None:
        self.config = replace(self.config, camera_index=max(0, int(value)))
        self._persist_settings()

    def _on_settings_camera_fps(self, value: int) -> None:
        self.config = replace(self.config, camera_fps=max(1, int(value)))
        self._persist_settings()

    def _on_settings_speech_language(self, language: str) -> None:
        value = str(language or "").strip()
        if not value:
            return
        self.config = replace(self.config, speech_language=value)
        if isinstance(self._worker, MicrophoneWorker):
            self._worker.set_language(self.config.speech_language)
        # Reflect the effective value (e.g. en-US with a non-English UI locale
        # follows the locale mapping).
        self.settings_page.sync_from_config(self.config)
        self._persist_settings()

    def _on_settings_allow_shell(self, enabled: bool) -> None:
        self.config = replace(self.config, allow_shell_commands=bool(enabled))
        self.dispatcher.allow_shell_commands = self.config.allow_shell_commands
        self._persist_settings()

    def _on_settings_start_in_tray(self, enabled: bool) -> None:
        self.config = replace(self.config, start_in_tray=bool(enabled))
        self._persist_settings()

    def _on_settings_routing_mode(self, mode: str) -> None:
        value = str(mode or "offline").strip().lower()
        if value not in {"offline", "online"}:
            value = "offline"
        self.config = replace(self.config, routing_mode=value)
        self.engine.routing_mode = self.config.routing_mode
        self._persist_settings()
        self._refresh_routing_badge()

    def _on_settings_gemini_key(self, key: str) -> None:
        # Never log the key; only the trimmed value is stored in config.json.
        value = str(key or "").strip()
        self.config = replace(self.config, gemini_api_key=value)
        self.router.set_api_key(value)
        self._persist_settings()
        self._refresh_routing_badge()

    def _on_settings_gemini_model(self, model: str) -> None:
        """Persist a Gemini model override and apply it to the live router."""
        value = str(model or "").strip()
        self.config = replace(self.config, gemini_model=value)
        self.router.set_model(value)
        self.settings_page.set_active_model(self.router.model)
        self._persist_settings()
        self._refresh_routing_badge()

    def _on_test_connection(self) -> None:
        """Explicit ``Test connection`` action: ping Gemini without leaking the key."""
        if not self.router.has_key:
            self.settings_page.set_connection_status(translate(self._locale, "settings_test_no_key"))
            return
        self.settings_page.set_connection_status(translate(self._locale, "settings_testing"))
        requested_model = self.router.model
        result = self.router.ping()
        if result.ok:
            used_model = result.model or requested_model
            if used_model != requested_model:
                status_text = translate(
                    self._locale,
                    "settings_test_ok_fallback",
                    model=used_model,
                    requested=requested_model,
                )
            else:
                status_text = translate(
                    self._locale,
                    "settings_test_ok_model",
                    model=used_model,
                )
            self.settings_page.set_connection_status(status_text)
        else:
            reason = self._reason_text(result.error_code or "network_error")
            status_text = translate(
                self._locale,
                "settings_test_failed_model",
                reason=reason,
                model=requested_model,
            )
            self.settings_page.set_connection_status(status_text)
            self._island_set(
                island_module.ERROR,
                detail=status_text,
            )
        self._refresh_routing_badge()

    # ---------------------------------------------------------- localization
    @staticmethod
    def _normalize_locale(code: str) -> str:
        value = str(code or "").strip().lower()
        if value in {meta["code"] for meta in LOCALES}:
            return value
        return "en"

    def _apply_locale(self, code: str, *, sync_speech: bool = True) -> None:
        self._locale = code
        # Keep config and the active voice worker in sync with the UI locale.
        # Unsupported locales leave speech_language untouched.
        if sync_speech:
            self.config = self.config.with_locale(code)
            if isinstance(self._worker, MicrophoneWorker):
                self._worker.set_language(self.config.speech_language)
        elif self.config.ui_language != code:
            self.config = replace(self.config, ui_language=code)
        meta = locale_meta(code)
        rtl = bool(meta["rtl"])
        app = QApplication.instance()
        if app is not None:
            app.setLayoutDirection(
                Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight
            )
        self.setLayoutDirection(
            Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight
        )
        self.top_bar.set_language(code, translate(code, "language"), rtl)
        self.top_bar.set_settings_label(translate(code, "settings_title"))
        self.landing_page.retranslate(code)
        self.hand_page.retranslate(code)
        self.voice_page.retranslate(code)
        self.settings_page.retranslate(code)
        self.settings_page.sync_from_config(self.config)
        if self._island is not None:
            self._island.set_locale(code)
        self._refresh_routing_badge()
        self._update_tray_texts()
        self._apply_footer_alignment(rtl)

    def _apply_footer_alignment(self, rtl: bool) -> None:
        layout = self.footer.layout()
        if layout is not None:
            layout.setDirection(
                layout.Direction.RightToLeft if rtl else layout.Direction.LeftToRight
            )

    def _on_language_selected(self, code: str) -> None:
        if code in {meta["code"] for meta in LOCALES}:
            self._apply_locale(code)
            self._persist_locale()

    def _persist_locale(self) -> None:
        self._persist_settings()

    # ------------------------------------------------------------- mode flow
    def _release_worker(self) -> None:
        worker = self._worker
        self._worker = None
        if worker is None:
            return
        try:
            worker.request_stop()
            worker.stop()
        except Exception:
            pass

    def start_mode(self, mode: str) -> None:
        """Stop any active mode, then initialize only the requested hardware."""
        if mode not in {"hand", "voice"}:
            return
        self._release_worker()
        self._active_mode = mode
        self._paused = False

        if mode == "hand":
            self.stack.setCurrentWidget(self.hand_page)
            self.hand_page.set_state("starting")
            self._start_hand_worker()
        else:
            self.stack.setCurrentWidget(self.voice_page)
            self.voice_page.set_state("idle")
            self._start_voice_worker()

        self._refresh_tray_menu()

    def _start_hand_worker(self) -> None:
        worker = CameraWorker(self.config)
        worker.frame_ready.connect(self.hand_page.set_frame)
        worker.status.connect(self._on_hand_status)
        worker.error.connect(self._on_hand_error)
        self._worker = worker
        worker.start()

    def _on_hand_status(self, status: str) -> None:
        if self._active_mode == "hand" and self._worker is not None:
            self.hand_page.set_state(status, paused=self._paused)

    def _on_hand_error(self, message: str) -> None:
        if self._active_mode != "hand":
            return
        if "not installed" in message.lower():
            error = translate(self._locale, "camera_needs_deps")
        else:
            error = translate(self._locale, "camera_error")
        self.hand_page.set_state("error", error=error, paused=False)

    def _start_voice_worker(self) -> None:
        worker = MicrophoneWorker(self.config, self.engine, self.dispatcher)
        worker.status.connect(self._on_voice_status)
        worker.error.connect(self._on_voice_error)
        worker.phrase_recognized.connect(self._on_voice_event)
        self._worker = worker
        worker.start()

    def _on_voice_status(self, status: str) -> None:
        if self._active_mode == "voice" and self._worker is not None:
            self.voice_page.set_state(status, paused=self._paused)
            if self._paused:
                self._island_set(island_module.PAUSED)
            elif status in {"hearing", "thinking"}:
                self._island_set(island_module.PROCESSING)
            else:
                self._island_set(island_module.LISTENING)

    def _on_voice_error(self, code: str) -> None:
        if self._active_mode != "voice":
            return
        if code == "dependencies":
            message = translate(self._locale, "voice_needs_deps")
        elif code == "speech":
            message = translate(self._locale, "voice_error")
        else:
            message = translate(self._locale, "voice_status_unavailable")
        self.voice_page.set_state("error", error=message, paused=False)
        self._island_set(island_module.ERROR, detail=message)

    def _is_settings_target(self, target: str) -> bool:
        """True when a close target names Windows/KovaSync Settings."""
        value = str(target or "").strip().strip('"').casefold()
        if value.startswith("ms-settings:"):
            return True
        normalized = value.replace("-", " ")
        return normalized in {
            "settings",
            "windows settings",
            "system settings",
            "الاعدادات",
            "الإعدادات",
            "السيتينغز",
            "سيتينغز",
            "السيتنجز",
            "سيتنجز",
        }

    def _close_internal_settings(self, phrase: str = "") -> bool:
        """Return from KovaSync's SettingsPage to the landing view when active."""
        if self.stack.currentWidget() is not self.settings_page:
            return False
        self.go_home()
        detail = translate(self._locale, "island_closed_title", target=translate(self._locale, "settings_title"))
        self._island_set(island_module.SUCCESS, detail=detail)
        if phrase:
            self.voice_page.set_recognition(phrase, detail)
        return True

    def _match_live_window(self, target: str):
        """Generic live-window matcher passed to the intent engine."""
        try:
            return self.dispatcher._find_live_window_matches(target)
        except Exception:
            return []

    def _live_context_for_router(self) -> dict[str, object]:
        """Read-only foreground/visible window context for online routing only."""
        if self.engine.routing_mode != "online":
            return {}
        try:
            return self.dispatcher.system_controller.desktop_context()
        except Exception:
            return {}

    def _failure_island_detail(self, result) -> str:
        """Explicit, localized reason for common failure codes."""
        code = str(getattr(result, "error_code", "") or "").casefold()
        if code == "window_not_found":
            return translate(self._locale, "island_window_not_found")
        if code == "close_window_failed":
            return translate(self._locale, "island_close_window_failed")
        if code in {"permission_denied", "access_denied", "requires_admin"}:
            return translate(self._locale, "island_requires_admin")
        return getattr(result, "detail", "") or getattr(result, "message", "")

    def _on_voice_event(self, event) -> None:
        result = event.result
        resolution = event.resolution
        # While KovaSync's own Settings view is open, a settings-close phrase
        # returns to the landing view even though mode hardware is released.
        if (
            resolution is not None
            and resolution.intent.action == "close"
            and self._is_settings_target(
                resolution.intent.target or (resolution.candidate.target if resolution.candidate else "")
            )
            and self._close_internal_settings(getattr(event, "phrase", ""))
        ):
            self.voice_page.set_candidates(())
            return
        if self._active_mode != "voice":
            return
        self._last_resolution = resolution
        confidence_pct = int(round(max(0.0, min(1.0, result.confidence)) * 100))
        if result.dispatched:
            if resolution is not None and resolution.intent.action == "close":
                action_text = result.message or "Closed application"
                target_label = result.target or "application"
                self._island_set(
                    island_module.EXECUTING,
                    text=translate(self._locale, "island_closed_title", target=target_label),
                )
                self._island_set(
                    island_module.SUCCESS,
                    detail=translate(self._locale, "island_closed_title", target=target_label),
                )
            elif result.candidate is not None:
                action_text = translate(
                    self._locale,
                    "voice_action_launched",
                    target=result.candidate.label,
                    confidence=confidence_pct,
                )
                self._island_set(
                    island_module.EXECUTING,
                    text=translate(self._locale, "island_executing", target=result.candidate.label),
                )
                self._island_set(
                    island_module.SUCCESS,
                    detail=translate(self._locale, "island_executing", target=result.candidate.label),
                )
            else:
                action_text = result.message or "Done"
                self._island_set(island_module.SUCCESS, detail=action_text)
            self.voice_page.set_candidates(())
        elif resolution is not None and resolution.ambiguous and resolution.candidates:
            action_text = translate(self._locale, "voice_action_ambiguous") + f" ({confidence_pct}%)"
            self._island_set(island_module.ERROR, detail=translate(self._locale, "voice_action_ambiguous"))
            self.voice_page.set_candidates(resolution.candidates[:3])
        elif resolution is not None and resolution.status == "unknown" and resolution.candidates:
            # Offer a web-search fallback as a selectable candidate.
            action_text = translate(self._locale, "voice_action_unknown")
            self._island_set(island_module.ERROR, detail=translate(self._locale, "voice_action_unknown"))
            self.voice_page.set_candidates(resolution.candidates[:1])
        else:
            detail = self._failure_island_detail(result)
            action_text = translate(self._locale, "voice_action_failed", detail=detail)
            self._island_set(island_module.ERROR, detail=detail)
            self.voice_page.set_candidates(())
        self.voice_page.set_recognition(event.phrase, self._with_routing_suffix(action_text, resolution))
        self._show_router_fallback_note(resolution)
        self._refresh_routing_badge()
        self._last_routing_source = self._routing_source_text(resolution)

    def _with_routing_suffix(self, text: str, resolution: Resolution | None) -> str:
        """Append the active routing source so misroutes are diagnosable."""
        source = self._routing_source_text(resolution)
        if not text:
            return text
        return f"{text} · {translate(self._locale, 'routing_debug_source', source=source)}"

    def _show_router_fallback_note(self, resolution: Resolution | None) -> None:
        """Non-intrusive Dynamic Island note when online routing fell back."""
        note = str(getattr(resolution, "note", "") or "")
        if not note:
            return
        self._island_set(
            island_module.LISTENING,
            text=translate(self._locale, "island_router_fallback"),
        )

    def _choose_candidate(self, index: int) -> None:
        resolution = self._last_resolution
        if resolution is None or not (0 <= index < len(resolution.candidates)):
            return
        candidate = resolution.candidates[index]
        phrase = resolution.intent.raw
        if (
            resolution.intent.action == "close"
            and self._is_settings_target(candidate.target or candidate.label)
            and self._close_internal_settings(phrase)
        ):
            self.voice_page.set_candidates(())
            return
        result = self.dispatcher._execute_candidate(resolution, candidate)
        confidence_pct = int(round(max(0.0, min(1.0, result.confidence)) * 100))
        if result.dispatched:
            if resolution.intent.action == "close":
                text = result.message or "Closed application"
            else:
                label = result.candidate.label if result.candidate is not None else candidate.label
                text = translate(
                    self._locale,
                    "voice_action_launched",
                    target=label,
                    confidence=confidence_pct,
                )
        else:
            text = translate(self._locale, "voice_action_failed", detail=self._failure_island_detail(result))
        self.voice_page.set_recognition(phrase, self._with_routing_suffix(text, resolution))
        if result.dispatched:
            self._island_set(island_module.SUCCESS, detail=text)
        else:
            self._island_set(island_module.ERROR, detail=self._failure_island_detail(result))
        self.voice_page.set_candidates(())
        self._last_routing_source = self._routing_source_text(resolution)

    def rescan_apps(self) -> None:
        """Rebuild the Windows app index in the background (never on the UI thread)."""
        if self._scan_thread is not None:
            return
        self._start_background_scan(reason="rescan")

    def _start_background_scan(self, *, reason: str = "cold-start") -> None:
        if self._scan_thread is not None:
            return
        has_apps = bool(self.app_index.apps)
        self.voice_page.set_catalog_info(len(self.app_index.apps), has_apps, scanning=True)
        thread = QThread(self)
        worker = _IndexScanWorker(self.app_index)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_scan_finished)
        worker.failed.connect(self._on_scan_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._on_scan_thread_finished)
        self._scan_thread = thread
        self._scan_worker = worker
        self._scan_reason = reason
        thread.start()

    def _on_scan_finished(self, apps: list) -> None:
        self._scan_worker = None
        app_list = list(apps or [])
        if self._quitting:
            return
        self.engine.update_apps(app_list)
        self.voice_page.set_catalog_info(len(app_list), bool(app_list))
        if self._scan_reason == "rescan":
            self.voice_page.set_recognition(
                "Rescan Apps",
                translate(self._locale, "voice_apps_found", count=len(app_list)),
            )

    def _on_scan_failed(self, message: str) -> None:
        self._scan_worker = None
        LOGGER.warning("App index scan failed: %s", message)
        if self._quitting:
            return
        self.voice_page.set_recognition("", str(message))
        self.voice_page.set_catalog_info(
            len(self.app_index.apps), bool(self.app_index.apps)
        )

    def _on_scan_thread_finished(self) -> None:
        self._scan_thread = None

    def _stop_scan_thread(self) -> None:
        thread = self._scan_thread
        worker = self._scan_worker
        if thread is None:
            return
        try:
            if worker is not None:
                for signal, slot in (
                    (worker.finished, self._on_scan_finished),
                    (worker.failed, self._on_scan_failed),
                ):
                    try:
                        signal.disconnect(slot)
                    except (RuntimeError, TypeError):
                        pass
            if thread.isRunning():
                thread.quit()
                if not thread.wait(1000):
                    # A blocking scan (e.g. PowerShell shortcut resolution) can
                    # outlive the window; detach it so Qt never destroys a
                    # running QThread when the window is deleted.
                    thread.setParent(None)
                    _DETACHED_SCAN_THREADS.add(thread)
                    thread.finished.connect(
                        lambda t=thread: _DETACHED_SCAN_THREADS.discard(t)
                    )
        except RuntimeError:
            pass
        self._scan_thread = None
        self._scan_worker = None

    def go_home(self) -> None:
        """Return to landing screen and release all hardware."""
        self._release_worker()
        self._active_mode = None
        self._paused = False
        self.stack.setCurrentWidget(self.landing_page)
        self._hide_island()
        self._refresh_tray_menu()

    def toggle_pause(self) -> None:
        if self._active_mode is None or self._worker is None:
            return
        self._paused = not self._paused
        self._worker.set_paused(self._paused)
        if self._active_mode == "hand":
            self.hand_page.set_state(
                "connected" if not self._paused else "starting",
                paused=self._paused,
            )
        else:
            self.voice_page.set_state(
                "listening" if not self._paused else "paused",
                paused=self._paused,
            )
            self._island_set(island_module.PAUSED if self._paused else island_module.LISTENING)
        self._refresh_tray_menu()

    # ---------------------------------------------------------- window events
    def changeEvent(self, event) -> None:  # noqa: N802
        if event.type() == QEvent.Type.WindowStateChange:
            if self.isMinimized():
                self._show_island()
            elif self.isVisible() and not self.isMinimized():
                self._hide_island()
        super().changeEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        """Hide to the tray on close unless the user explicitly chose Exit."""
        if not self._quitting and self.tray.isVisible():
            # Keep hardware paused while hidden so the tray app stays light.
            if self._active_mode is not None and self._worker is not None:
                self._paused = True
                self._worker.set_paused(True)
                self._refresh_tray_menu()
            event.ignore()
            self.hide()
            self._show_island()
            if not self._tray_notice_shown:
                self._tray_notice_shown = True
                self.tray.showMessage(
                    translate(self._locale, "app_name"),
                    translate(self._locale, "tray_tip"),
                    QSystemTrayIcon.MessageIcon.Information,
                    2500,
                )
            return
        self._shutdown()
        event.accept()

    def _shutdown(self) -> None:
        self._tray_timer.stop()
        self._hide_island()
        self._release_worker()
        self._stop_scan_thread()
        if self.tray.isVisible():
            self.tray.hide()

    def exit_app(self) -> None:
        self._quitting = True
        self._shutdown()
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()
