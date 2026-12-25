"""Voice Tracking mode view: flat status rows and a reading history."""

from __future__ import annotations

from typing import Iterable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from locales.translations import translate
from ui.components import BackButton
from ui.icons import IconWidget
from ui.styles import COLORS, SPACING, apply_tabular_numerals


class Hairline(QFrame):
    """One-pixel subtle divider."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Hairline")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFixedHeight(1)


class VoicePage(QWidget):
    """Voice Tracking screen; microphone lifecycle is controlled by the main window."""

    back_requested = Signal()
    pause_toggled = Signal()
    rescan_requested = Signal()
    candidate_selected = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ModePage")
        self._locale = "en"
        self._status = "idle"
        self._error = ""
        self._paused = False
        self._last_phrase = ""
        self._last_action = ""
        self._candidate_labels: list[tuple[str, str]] = []
        self._candidate_buttons: list[QPushButton] = []
        self._apps_count = 0
        self._scanning = False
        self._scan_complete = False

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

        self.badge = QLabel()
        self.badge.setObjectName("StatusBadge")
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self.badge)
        header.addSpacing(4)

        self.rescan_button = QPushButton()
        self.rescan_button.setObjectName("GhostButton")
        self.rescan_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rescan_button.clicked.connect(self.rescan_requested.emit)
        header.addWidget(self.rescan_button)

        self.pause_button = QPushButton()
        self.pause_button.setObjectName("GhostButton")
        self.pause_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pause_button.clicked.connect(self.pause_toggled.emit)
        header.addWidget(self.pause_button)
        layout.addLayout(header)
        layout.addSpacing(12)

        self.subtitle = QLabel()
        self.subtitle.setObjectName("MutedLabel")
        self.subtitle.setStyleSheet(f"color: {COLORS['muted']}; font-size: 12px;")
        layout.addWidget(self.subtitle)
        layout.addSpacing(14)

        divider_top = Hairline()
        layout.addWidget(divider_top)

        # Status row: monochrome icon + state label + live caption.
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 14, 0, 12)
        status_row.setSpacing(10)
        self.icon = IconWidget("wave", 20, COLORS["icon"])
        status_row.addWidget(self.icon)
        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self.listening_label = QLabel()
        self.listening_label.setStyleSheet(f"font-size: 15px; font-weight: 600; color: {COLORS['text']};")
        text_col.addWidget(self.listening_label)
        self.help_label = QLabel()
        self.help_label.setWordWrap(True)
        self.help_label.setStyleSheet(f"color: {COLORS['muted']}; font-size: 12px;")
        text_col.addWidget(self.help_label)
        status_row.addLayout(text_col, 1)

        self.live_dot = QLabel("●")
        self.live_dot.setStyleSheet(f"color: {COLORS['dot_off']}; font-size: 9px;")
        self.live_caption = QLabel()
        self.live_caption.setStyleSheet(f"color: {COLORS['subtle']}; font-size: 11px;")
        status_row.addWidget(self.live_dot, 0, Qt.AlignmentFlag.AlignTop)
        status_row.addWidget(self.live_caption, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(status_row)

        self.error_label = QLabel()
        self.error_label.setObjectName("ErrorLabel")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)

        layout.addWidget(Hairline())

        # Reading rows: label on the left, value on the right (flat sections).
        self.phrase_caption, self.phrase_value = self._reading_row(layout, first=True, last=False)
        layout.addWidget(Hairline())
        self.action_caption, self.action_value = self._reading_row(layout, first=False, last=True)
        layout.addWidget(Hairline())

        # Candidates (only visible for ambiguous/unknown phrases).
        self.candidates_box = QWidget()
        self.candidates_box.setVisible(False)
        candidates_layout = QVBoxLayout(self.candidates_box)
        candidates_layout.setContentsMargins(0, 12, 0, 0)
        candidates_layout.setSpacing(8)
        self.candidates_caption = QLabel()
        self.candidates_caption.setObjectName("SectionLabel")
        candidates_layout.addWidget(self.candidates_caption)
        self.candidates_row = QHBoxLayout()
        self.candidates_row.setSpacing(6)
        candidates_layout.addLayout(self.candidates_row)
        layout.addWidget(self.candidates_box)

        layout.addStretch(1)

        self.catalog_label = QLabel()
        self.catalog_label.setStyleSheet(f"color: {COLORS['subtle']}; font-size: 11px;")
        layout.addWidget(self.catalog_label)
        layout.addSpacing(8)
        self.retranslate(self._locale)

    @staticmethod
    def _reading_row(parent_layout: QVBoxLayout, *, first: bool, last: bool):
        _ = first, last
        row = QHBoxLayout()
        row.setContentsMargins(0, 12, 0, 12)
        row.setSpacing(16)
        caption = QLabel()
        caption.setObjectName("SectionLabel")
        caption.setFixedWidth(104)
        caption.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        row.addWidget(caption)
        value = QLabel()
        value.setObjectName("ValueLabel")
        value.setWordWrap(True)
        value.setMinimumHeight(34)
        value.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        apply_tabular_numerals(value.font())
        row.addWidget(value, 1)
        parent_layout.addLayout(row)
        return caption, value

    def set_state(self, status: str, error: str = "", paused: bool = False) -> None:
        self._status = status
        self._error = error
        self._paused = paused
        self._apply_state()

    def set_recognition(self, phrase: str, action: str) -> None:
        self._last_phrase = phrase
        self._last_action = action
        self._apply_recognition()

    def set_candidates(self, candidates: Iterable[object]) -> None:
        """Display clickable candidates for an ambiguous or unmatched phrase."""
        items = list(candidates)
        self._candidate_labels = []
        for button in self._candidate_buttons:
            self.candidates_row.removeWidget(button)
            button.deleteLater()
        self._candidate_buttons.clear()

        for index, item in enumerate(items[:3]):
            label = str(getattr(item, "label", item))
            self._candidate_labels.append((label, ""))
            button = QPushButton()
            button.setObjectName("GhostButton")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setProperty("choice", index)
            button.clicked.connect(lambda _checked=False, i=index: self.candidate_selected.emit(i))
            button.setText(label)
            button.setToolTip(label)
            self.candidates_row.addWidget(button, 1)
            self._candidate_buttons.append(button)

        self.candidates_caption.setText(translate(self._locale, "voice_candidates"))
        self.candidates_box.setVisible(bool(items))

    def set_catalog_info(self, apps_count: int, scanned: bool, scanning: bool = False) -> None:
        self._apps_count = apps_count
        self._scanning = scanning
        self._scan_complete = scanned
        if scanning:
            self.catalog_label.setText(translate(self._locale, "voice_scanning"))
        elif apps_count:
            self.catalog_label.setText(translate(self._locale, "voice_apps_found", count=apps_count))
        else:
            self.catalog_label.setText(translate(self._locale, "voice_apps_none"))
        self.rescan_button.setEnabled(not scanning)

    def retranslate(self, locale: str) -> None:
        self._locale = locale
        rtl = locale == "ar"
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight)
        self.back_button.set_text(translate(locale, "back"), rtl)
        self.title.setText(translate(locale, "voice_title"))
        self.subtitle.setText(translate(locale, "voice_subtitle"))
        self.phrase_caption.setText(translate(locale, "last_phrase"))
        self.action_caption.setText(translate(locale, "last_action"))
        self.help_label.setText(translate(locale, "listening_help"))
        self.live_caption.setText(translate(locale, "tray_tip"))
        self.rescan_button.setText(translate(locale, "voice_rescan_apps"))
        self.candidates_caption.setText(translate(locale, "voice_candidates"))
        self.set_catalog_info(self._apps_count, bool(self._apps_count), self._scanning)
        self._apply_state()
        self._apply_recognition()

    def _status_text(self) -> str:
        if self._paused:
            return translate(self._locale, "voice_status_paused")
        return {
            "idle": translate(self._locale, "voice_status_idle"),
            "listening": translate(self._locale, "voice_status_listening"),
            "hearing": translate(self._locale, "voice_status_listening"),
            "thinking": translate(self._locale, "voice_status_listening"),
            "error": translate(self._locale, "voice_status_unavailable"),
        }.get(self._status, translate(self._locale, "voice_status_idle"))

    def _set_badge(self, text: str, active: bool) -> None:
        self.badge.setText(text)
        self.badge.setProperty("active", active)
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)

    def _apply_state(self) -> None:
        status_text = self._status_text()
        self.listening_label.setText(status_text)
        active = not self._paused and self._status in {"listening", "hearing", "thinking"}
        self._set_badge(status_text, active)
        self.pause_button.setText(
            translate(self._locale, "tray_resume") if self._paused else translate(self._locale, "tray_pause")
        )
        if self._status == "error":
            self.error_label.setText(self._error or translate(self._locale, "voice_needs_deps"))
            self.live_dot.setStyleSheet(f"color: {COLORS['danger']}; font-size: 9px;")
        elif self._paused:
            self.error_label.setText("")
            self.live_dot.setStyleSheet(f"color: {COLORS['warning']}; font-size: 9px;")
        else:
            self.error_label.setText("")
            self.live_dot.setStyleSheet(f"color: {COLORS['accent']}; font-size: 9px;")

    def _apply_recognition(self) -> None:
        self.phrase_value.setText(self._last_phrase or translate(self._locale, "no_phrase"))
        self.action_value.setText(self._last_action or translate(self._locale, "no_action"))
