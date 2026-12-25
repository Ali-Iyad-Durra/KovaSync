"""Reusable UI primitives: mode rows, top bar, footer, and back control."""

from __future__ import annotations

from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpacerItem,
    QVBoxLayout,
    QWidget,
)

from locales.translations import LOCALES
from ui.icons import IconWidget
from ui.styles import COLORS


class LanguageComboBox(QComboBox):
    """Combo box with a hand-painted chevron for consistent dark-theme contrast."""

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(COLORS["muted"]), 1.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        x = self.width() - 15
        y = self.height() / 2 - 2
        painter.drawLine(x - 3, y, x, y + 3)
        painter.drawLine(x, y + 3, x + 3, y)
        painter.end()

    def sizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        return QSize(max(hint.width() + 6, 112), hint.height())


class TopBar(QWidget):
    """Compact language selector and settings access, mirrored for RTL languages."""

    settings_requested = Signal()

    def __init__(self, on_language, on_settings=None, parent=None) -> None:
        super().__init__(parent)
        self._on_language = on_language
        self._on_settings = on_settings
        self._current_code = "en"
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 12, 20, 0)
        layout.setSpacing(8)

        self.settings_button = QPushButton("Settings")
        self.settings_button.setObjectName("SubtleButton")
        self.settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_button.setToolTip("Settings")
        self.settings_button.setAccessibleName("Settings")
        if on_settings is not None:
            self.settings_requested.connect(on_settings)
        self.settings_button.clicked.connect(self.settings_requested.emit)

        self.leading_stretch = QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.language_label = QLabel()
        self.language_label.setObjectName("LanguageLabel")
        self.language_label.setStyleSheet(f"color: {COLORS['subtle']}; font-size: 11px;")
        layout.addWidget(self.language_label)

        self.language_combo = LanguageComboBox()
        self.language_combo.setToolTip("Language")
        self.language_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        for meta in LOCALES:
            self.language_combo.addItem(meta["native_label"], meta["code"])
        self.language_combo.setMinimumWidth(112)
        self.language_combo.setMaxVisibleItems(8)
        self.language_combo.setAccessibleName("Language")
        self.language_combo.currentIndexChanged.connect(self._emit_language)
        layout.addWidget(self.language_combo)
        layout.addWidget(self.settings_button)
        layout.addItem(self.leading_stretch)

    def _emit_language(self, index: int) -> None:
        code = self.language_combo.itemData(index)
        if code:
            self._current_code = code
            self._on_language(code)

    def set_settings_label(self, text: str) -> None:
        self.settings_button.setText(text)
        self.settings_button.setToolTip(text)
        self.settings_button.setAccessibleName(text)

    def set_language(self, code: str, label: str, rtl: bool) -> None:
        self._current_code = code
        index = self.language_combo.findData(code)
        if index >= 0 and index != self.language_combo.currentIndex():
            self.language_combo.blockSignals(True)
            self.language_combo.setCurrentIndex(index)
            self.language_combo.blockSignals(False)
        self.language_label.setText(label)
        self.language_combo.setToolTip(label)

        # Keep the whole top bar canonical LTR; move the selector group from the
        # end (top-right) to the start (top-left) when Arabic/RTL is active.
        layout = self.layout()
        if isinstance(layout, QHBoxLayout):
            layout.setDirection(QHBoxLayout.Direction.LeftToRight)
            layout.removeItem(self.leading_stretch)
            layout.removeWidget(self.settings_button)
            layout.removeWidget(self.language_label)
            layout.removeWidget(self.language_combo)
            if rtl:
                layout.insertWidget(0, self.language_label)
                layout.insertWidget(1, self.language_combo)
                layout.insertWidget(2, self.settings_button)
                layout.insertItem(3, self.leading_stretch)
            else:
                layout.insertItem(0, self.leading_stretch)
                layout.insertWidget(1, self.language_label)
                layout.insertWidget(2, self.language_combo)
                layout.insertWidget(3, self.settings_button)
        self.language_label.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.language_combo.setLayoutDirection(Qt.LayoutDirection.LeftToRight)


class Footer(QWidget):
    """Quiet Codeshift Studio signature."""

    def __init__(self, label: str = "Codeshift Studio", parent=None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 14)
        layout.addStretch(1)
        self.label = QLabel(label)
        self.label.setObjectName("FooterLabel")
        self.label.setStyleSheet(f"color: {COLORS['subtle']}; font-size: 11px; letter-spacing: 0.4px;")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.label)
        layout.addStretch(1)


class BackButton(QPushButton):
    """Compact back control that adapts its arrow to the reading direction."""

    def __init__(self, parent=None) -> None:
        super().__init__("Back", parent)
        self.setObjectName("GhostButton")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_text(self, text: str, rtl: bool) -> None:
        arrow = "→" if rtl else "←"
        self.setText(f"{arrow}  {text}")


class ModeCard(QFrame):
    """Flat, selectable mode row (kept as QFrame for existing callers)."""

    clicked = Signal(str)

    def __init__(self, mode: str, icon_kind: str, title: str, description: str, parent=None) -> None:
        super().__init__(parent)
        self.mode = mode
        self._hovered = False
        self._pressed = False
        self.setObjectName("Card")
        self.setProperty("pressed", False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumSize(260, 68)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(title)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(14)

        self.icon = IconWidget(icon_kind, 22, COLORS["icon"])
        layout.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("CardTitle")
        self.title_label.setWordWrap(True)
        text_col.addWidget(self.title_label)

        self.description_label = QLabel(description)
        self.description_label.setObjectName("CardDescription")
        self.description_label.setWordWrap(True)
        text_col.addWidget(self.description_label)
        layout.addLayout(text_col, 1)

    def set_content(self, title: str, description: str) -> None:
        self.title_label.setText(title)
        self.description_label.setText(description)
        self.setAccessibleName(title)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.setProperty("pressed", True)
            self.style().unpolish(self)
            self.style().polish(self)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        was_pressed = self._pressed
        self._pressed = False
        self.setProperty("pressed", False)
        self.style().unpolish(self)
        self.style().polish(self)
        if was_pressed and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.mode)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit(self.mode)
            return
        super().keyPressEvent(event)
