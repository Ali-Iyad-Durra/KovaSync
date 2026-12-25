"""Settings view: flat rows over the persisted config.json options."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.config import AppConfig, DEFAULT_GEMINI_MODEL, UI_LOCALE_SPEECH_LANGUAGES
from locales.translations import LOCALES, locale_meta, translate
from ui.components import BackButton, LanguageComboBox
from ui.styles import COLORS, SPACING

CAMERA_FPS_OPTIONS: tuple[int, ...] = (15, 24, 30, 60)
CAMERA_INDEX_OPTIONS: tuple[int, ...] = tuple(range(10))
SPEECH_LANGUAGE_OPTIONS: tuple[str, ...] = tuple(UI_LOCALE_SPEECH_LANGUAGES.values())


class Hairline(QFrame):
    """One-pixel subtle divider."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Hairline")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFixedHeight(1)


class SettingsPage(QWidget):
    """Settings screen; persistence and runtime updates live in MainWindow."""

    back_requested = Signal()
    camera_index_changed = Signal(int)
    camera_fps_changed = Signal(int)
    speech_language_changed = Signal(str)
    allow_shell_changed = Signal(bool)
    start_in_tray_changed = Signal(bool)
    routing_mode_changed = Signal(str)
    gemini_api_key_changed = Signal(str)
    gemini_model_changed = Signal(str)
    test_connection_requested = Signal()
    locale_changed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ModePage")
        self._locale = "en"
        self._status_kind = ""
        self._syncing = False
        self._active_model = DEFAULT_GEMINI_MODEL
        self._connection_status = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING["page_x"], SPACING["page_top"], SPACING["page_x"], 0)
        layout.setSpacing(0)

        header = QHBoxLayout()
        header.setSpacing(10)
        self.back_button = BackButton()
        self.back_button.clicked.connect(self.back_requested.emit)
        header.addWidget(self.back_button)
        header.addSpacing(4)
        self.title = QLabel()
        self.title.setObjectName("ModeTitle")
        header.addWidget(self.title)
        header.addStretch(1)
        layout.addLayout(header)
        layout.addSpacing(12)

        self.subtitle = QLabel()
        self.subtitle.setObjectName("MutedLabel")
        self.subtitle.setStyleSheet(f"color: {COLORS['muted']}; font-size: 12px;")
        self.subtitle.setWordWrap(True)
        layout.addWidget(self.subtitle)
        layout.addSpacing(14)
        layout.addWidget(Hairline())

        self.camera_index_label, self.camera_index_combo = self._row(
            layout, CAMERA_INDEX_OPTIONS, int
        )
        self.camera_fps_label, self.camera_fps_combo = self._row(
            layout, CAMERA_FPS_OPTIONS, int
        )
        self.speech_language_label, self.speech_language_combo = self._row(
            layout, SPEECH_LANGUAGE_OPTIONS, str
        )
        self.allow_shell_label, self.allow_shell_combo = self._boolean_row(layout)
        self.start_in_tray_label, self.start_in_tray_combo = self._boolean_row(layout)

        # Intent routing: Offline (local only) vs Online (Gemini opt-in).
        self.routing_label, self.routing_combo = self._row(layout, (), str)
        self.routing_combo.addItem("Offline", "offline")
        self.routing_combo.addItem("Online", "online")

        # Gemini API key row (masked; enabled only when Online is selected).
        key_row = QHBoxLayout()
        key_row.setContentsMargins(0, 12, 0, 12)
        key_row.setSpacing(16)
        self.gemini_key_label = QLabel()
        self.gemini_key_label.setObjectName("SectionLabel")
        self.gemini_key_label.setMinimumWidth(150)
        self.gemini_key_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        key_row.addWidget(self.gemini_key_label)
        key_row.addStretch(1)
        self.gemini_key_edit = QLineEdit()
        self.gemini_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.gemini_key_edit.setMinimumWidth(260)
        self.gemini_key_edit.setPlaceholderText("Gemini API key")
        self.gemini_key_edit.setEnabled(False)
        key_row.addWidget(self.gemini_key_edit)
        # Model override row (text; blank falls back to the default model).
        self.gemini_model_edit = QLineEdit()
        self.gemini_model_edit.setPlaceholderText(DEFAULT_GEMINI_MODEL)
        self.gemini_model_edit.setMinimumWidth(180)
        self.gemini_model_edit.setEnabled(False)
        key_row.addWidget(self.gemini_model_edit)
        self.test_connection_button = QPushButton()
        self.test_connection_button.setObjectName("GhostButton")
        self.test_connection_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_connection_button.setEnabled(False)
        self.test_connection_button.clicked.connect(self.test_connection_requested.emit)
        key_row.addWidget(self.test_connection_button)
        layout.addLayout(key_row)
        self.connection_status_label = QLabel()
        self.connection_status_label.setObjectName("SmallMuted")
        self.connection_status_label.setWordWrap(True)
        layout.addWidget(self.connection_status_label)
        # Short hint showing the active Gemini model name (never the key).
        self.gemini_model_hint_label = QLabel()
        self.gemini_model_hint_label.setObjectName("SmallMuted")
        self.gemini_model_hint_label.setWordWrap(True)
        layout.addWidget(self.gemini_model_hint_label)
        layout.addWidget(Hairline())

        # UI locale row (same 8 locales as the top bar; native labels).
        self.locale_label, self.locale_combo = self._row(layout, (), str)
        for meta in LOCALES:
            self.locale_combo.addItem(meta["native_label"], meta["code"])

        layout.addStretch(1)

        self.status_label = QLabel()
        self.status_label.setObjectName("SmallMuted")
        layout.addWidget(self.status_label)
        layout.addSpacing(8)

        self.camera_index_combo.currentIndexChanged.connect(self._emit_camera_index)
        self.camera_fps_combo.currentIndexChanged.connect(self._emit_camera_fps)
        self.speech_language_combo.currentIndexChanged.connect(self._emit_speech_language)
        self.allow_shell_combo.currentIndexChanged.connect(self._emit_allow_shell)
        self.start_in_tray_combo.currentIndexChanged.connect(self._emit_start_in_tray)
        self.routing_combo.currentIndexChanged.connect(self._emit_routing_mode)
        self.gemini_key_edit.textChanged.connect(self._emit_gemini_key)
        self.gemini_model_edit.textChanged.connect(self._emit_gemini_model)
        self.locale_combo.currentIndexChanged.connect(self._emit_locale)
        self.retranslate(self._locale)

    # ------------------------------------------------------------------ rows
    def _row(self, layout: QVBoxLayout, values: tuple, kind: type):
        row = QHBoxLayout()
        row.setContentsMargins(0, 12, 0, 12)
        row.setSpacing(16)
        caption = QLabel()
        caption.setObjectName("SectionLabel")
        caption.setMinimumWidth(150)
        caption.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(caption)
        row.addStretch(1)
        combo = LanguageComboBox()
        combo.setCursor(Qt.CursorShape.PointingHandCursor)
        combo.setMinimumWidth(160)
        for value in values:
            combo.addItem(str(value), kind(value))
        row.addWidget(combo)
        layout.addLayout(row)
        layout.addWidget(Hairline())
        return caption, combo

    def _boolean_row(self, layout: QVBoxLayout):
        caption, combo = self._row(layout, (), bool)
        combo.addItem("", False)
        combo.addItem("", True)
        return caption, combo

    # ---------------------------------------------------------------- state
    def sync_from_config(self, config: AppConfig) -> None:
        """Reflect the current config values without emitting change signals."""
        self._syncing = True
        try:
            self._select(self.camera_index_combo, int(config.camera_index), str)
            self._select(self.camera_fps_combo, int(config.camera_fps), str)
            self._select(self.speech_language_combo, str(config.speech_language), str)
            self._select(self.allow_shell_combo, bool(config.allow_shell_commands), bool)
            self._select(self.start_in_tray_combo, bool(config.start_in_tray), bool)
            self._select(self.routing_combo, str(config.routing_mode), str)
            self.gemini_key_edit.blockSignals(True)
            self.gemini_key_edit.setText(str(config.gemini_api_key or ""))
            self.gemini_key_edit.blockSignals(False)
            model = str(config.gemini_model or "").strip() or DEFAULT_GEMINI_MODEL
            self._active_model = model
            self.gemini_model_edit.blockSignals(True)
            # Show the persisted override, or a blank box that previews the
            # default model in its placeholder.
            self.gemini_model_edit.setText("" if model == DEFAULT_GEMINI_MODEL else model)
            self.gemini_model_edit.blockSignals(False)
            online = str(config.routing_mode) == "online"
            self.gemini_key_edit.setEnabled(online)
            self.gemini_model_edit.setEnabled(online)
            self.test_connection_button.setEnabled(
                online and bool(str(config.gemini_api_key or "").strip())
            )
            self._refresh_model_hint()
            self._select(self.locale_combo, str(config.ui_language), str)
        finally:
            self._syncing = False

    @staticmethod
    def _select(combo: LanguageComboBox, value, kind) -> None:
        index = combo.findData(kind(value))
        if index < 0 and kind is int:
            combo.addItem(str(value), int(value))
            index = combo.findData(int(value))
        elif index < 0 and kind is str:
            combo.addItem(str(value), str(value))
            index = combo.findData(str(value))
        if index >= 0:
            combo.blockSignals(True)
            combo.setCurrentIndex(index)
            combo.blockSignals(False)

    def set_status(self, kind: str) -> None:
        """Show a terse saved/failed caption (``kind``: ''|'saved'|'failed')."""
        self._status_kind = kind
        self._apply_status()

    def set_connection_status(self, text: str) -> None:
        """Show the result of a Test connection attempt (never includes the key)."""
        self._connection_status = str(text or "")
        self.connection_status_label.setText(self._connection_status)

    @property
    def active_model(self) -> str:
        """The active Gemini model name (override or built-in default)."""
        return self._active_model or DEFAULT_GEMINI_MODEL

    def set_active_model(self, model: str) -> None:
        """Update the active-model hint (does not change the text box)."""
        value = str(model or "").strip() or DEFAULT_GEMINI_MODEL
        self._active_model = value
        self._refresh_model_hint()

    def _refresh_model_hint(self) -> None:
        self.gemini_model_hint_label.setText(
            translate(self._locale, "settings_gemini_model_hint", model=self.active_model)
        )

    def _apply_status(self) -> None:
        if self._status_kind == "saved":
            self.status_label.setText(translate(self._locale, "settings_saved"))
        elif self._status_kind == "failed":
            self.status_label.setText(translate(self._locale, "settings_save_failed"))
        else:
            self.status_label.setText("")

    # ---------------------------------------------------------------- signals
    def _emit_camera_index(self, index: int) -> None:
        if self._syncing:
            return
        value = self.camera_index_combo.itemData(index)
        if value is not None:
            self.camera_index_changed.emit(int(value))

    def _emit_camera_fps(self, index: int) -> None:
        if self._syncing:
            return
        value = self.camera_fps_combo.itemData(index)
        if value is not None:
            self.camera_fps_changed.emit(int(value))

    def _emit_speech_language(self, index: int) -> None:
        if self._syncing:
            return
        value = self.speech_language_combo.itemData(index)
        if value:
            self.speech_language_changed.emit(str(value))

    def _emit_allow_shell(self, index: int) -> None:
        if self._syncing:
            return
        value = self.allow_shell_combo.itemData(index)
        if value is not None:
            self.allow_shell_changed.emit(bool(value))

    def _emit_start_in_tray(self, index: int) -> None:
        if self._syncing:
            return
        value = self.start_in_tray_combo.itemData(index)
        if value is not None:
            self.start_in_tray_changed.emit(bool(value))

    def _emit_routing_mode(self, index: int) -> None:
        if self._syncing:
            return
        mode = self.routing_combo.itemData(index)
        if mode:
            online = str(mode) == "online"
            self.gemini_key_edit.setEnabled(online)
            self.gemini_model_edit.setEnabled(online)
            self.test_connection_button.setEnabled(
                online and bool(self.gemini_key_edit.text().strip())
            )
            self.routing_mode_changed.emit(str(mode))

    def _emit_gemini_key(self, text: str) -> None:
        if self._syncing:
            return
        value = str(text or "").strip()
        online = self.routing_combo.currentData() == "online"
        self.test_connection_button.setEnabled(online and bool(value))
        self.gemini_api_key_changed.emit(value)

    def _emit_gemini_model(self, text: str) -> None:
        if self._syncing:
            return
        value = str(text or "").strip() or DEFAULT_GEMINI_MODEL
        self._active_model = value
        self._refresh_model_hint()
        self.gemini_model_changed.emit(value)

    def _emit_locale(self, index: int) -> None:
        if self._syncing:
            return
        code = self.locale_combo.itemData(index)
        if code:
            self.locale_changed.emit(str(code))

    # ------------------------------------------------------------ translation
    def retranslate(self, locale: str) -> None:
        self._locale = locale
        rtl = bool(locale_meta(locale)["rtl"])
        self.setLayoutDirection(
            Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight
        )
        self.back_button.set_text(translate(locale, "back"), rtl)
        self.title.setText(translate(locale, "settings_title"))
        self.subtitle.setText(translate(locale, "settings_subtitle"))
        self.camera_index_label.setText(translate(locale, "settings_camera_index"))
        self.camera_fps_label.setText(translate(locale, "settings_camera_fps"))
        self.speech_language_label.setText(translate(locale, "settings_speech_language"))
        self.allow_shell_label.setText(translate(locale, "settings_shell"))
        self.start_in_tray_label.setText(translate(locale, "settings_start_in_tray"))
        self.routing_label.setText(translate(locale, "settings_routing"))
        self.gemini_key_label.setText(translate(locale, "settings_gemini_key"))
        self.gemini_key_edit.setPlaceholderText(translate(locale, "settings_gemini_key"))
        self.gemini_model_edit.setPlaceholderText(DEFAULT_GEMINI_MODEL)
        self.test_connection_button.setText(translate(locale, "settings_test_connection"))
        self.locale_label.setText(translate(locale, "language"))
        self._refresh_model_hint()

        # Refresh the terse Off/On item captions while keeping selections.
        self._retranslate_boolean(self.allow_shell_combo)
        self._retranslate_boolean(self.start_in_tray_combo)
        self._retranslate_routing()
        self._apply_status()

    def _retranslate_routing(self) -> None:
        offline_index = self.routing_combo.findData("offline")
        online_index = self.routing_combo.findData("online")
        if offline_index >= 0:
            self.routing_combo.setItemText(offline_index, translate(self._locale, "settings_routing_offline"))
        if online_index >= 0:
            self.routing_combo.setItemText(online_index, translate(self._locale, "settings_routing_online"))

    def _retranslate_boolean(self, combo: LanguageComboBox) -> None:
        off_index = combo.findData(False)
        on_index = combo.findData(True)
        if off_index >= 0:
            combo.setItemText(off_index, translate(self._locale, "settings_off"))
        if on_index >= 0:
            combo.setItemText(on_index, translate(self._locale, "settings_on"))
