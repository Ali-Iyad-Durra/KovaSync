"""Hand Tracking mode view with a flat live camera viewport."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from locales.translations import translate
from ui.components import BackButton
from ui.icons import IconWidget
from ui.styles import COLORS, SPACING


class CameraViewport(QFrame):
    """Paints the latest camera frame clipped to small, crisp corners."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Viewport")
        self.setMinimumSize(480, 300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._image: QImage | None = None
        self._placeholder_icon = IconWidget("camera", 28, COLORS["subtle"])
        self._placeholder_icon.setParent(self)
        self._placeholder_icon.hide()
        self._placeholder_text = ""
        self._show_placeholder = True
        self._radius = SPACING["radius_row"]

    def set_placeholder(self, text: str) -> None:
        self._placeholder_text = text
        self._show_placeholder = True
        self._image = None
        self._position_placeholder()
        self.update()

    def set_frame(self, frame) -> None:
        """Convert an OpenCV BGR numpy frame to a QImage without extra copies."""
        try:
            if frame is None or getattr(frame, "size", 0) == 0:
                return
            height, width = frame.shape[:2]
            rgb = frame[:, :, ::-1]
            rgb = rgb.copy(order="C")
            image = QImage(
                rgb.data,
                width,
                height,
                int(rgb.strides[0]),
                QImage.Format.Format_RGB888,
            ).copy()
            self._image = image
            self._show_placeholder = False
            self.update()
        except Exception:
            # A malformed frame should never crash the UI thread.
            return

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._position_placeholder()

    def _position_placeholder(self) -> None:
        size = 28
        self._placeholder_icon.setGeometry(
            (self.width() - size) // 2,
            self.height() // 2 - size - 8,
            size,
            size,
        )

    def paintEvent(self, event) -> None:  # noqa: N802
        _ = event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        full = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(full.adjusted(1, 1, -1, -1), self._radius, self._radius)
        painter.setClipPath(clip)

        painter.fillRect(self.rect(), QColor("#0C0D10"))

        if self._image is not None and not self._show_placeholder:
            target = full
            source_ratio = self._image.width() / max(1, self._image.height())
            target_ratio = full.width() / max(1, full.height())
            if source_ratio > target_ratio:
                new_w = full.height() * source_ratio
                offset = (new_w - full.width()) / 2
                target = QRectF(full.x() - offset, full.y(), new_w, full.height())
            else:
                new_h = full.width() / max(0.001, source_ratio)
                offset = (new_h - full.height()) / 2
                target = QRectF(full.x(), full.y() - offset, full.width(), new_h)
            painter.drawImage(target, self._image)
        else:
            painter.setPen(QColor(COLORS["subtle"]))
            font = painter.font()
            font.setPointSize(10)
            painter.setFont(font)
            text_rect = QRectF(20, self.height() / 2 + 2, self.width() - 40, 48)
            painter.drawText(
                text_rect,
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                self._placeholder_text,
            )

        # Hairline border on top of the frame.
        painter.setClipping(False)
        painter.setPen(QColor(COLORS["border"]))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(full.adjusted(1, 1, -1, -1), self._radius, self._radius)
        painter.end()


class HandPage(QWidget):
    """Hand Tracking screen; camera lifecycle is controlled by the main window."""

    back_requested = Signal()
    pause_toggled = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ModePage")
        self._locale = "en"
        self._status = "starting"
        self._error = ""
        self._paused = False
        self._has_frame = False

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
        layout.addSpacing(12)

        self.viewport = CameraViewport()
        layout.addWidget(self.viewport, 1)
        layout.addSpacing(10)

        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(8)
        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet(f"color: {COLORS['dot_off']}; font-size: 9px;")
        status_row.addWidget(self.status_dot)
        self.pipeline_label = QLabel()
        self.pipeline_label.setStyleSheet(f"color: {COLORS['muted']}; font-size: 11px;")
        status_row.addWidget(self.pipeline_label)
        status_row.addStretch(1)
        self.error_label = QLabel()
        self.error_label.setObjectName("ErrorLabel")
        self.error_label.setWordWrap(True)
        status_row.addWidget(self.error_label, 1)
        layout.addLayout(status_row)
        layout.addSpacing(8)
        self.retranslate(self._locale)

    def set_state(self, status: str, error: str = "", paused: bool = False) -> None:
        self._status = status
        self._error = error
        self._paused = paused
        self._apply_state()

    def set_frame(self, frame) -> None:
        self._has_frame = True
        self.viewport.set_frame(frame)

    def retranslate(self, locale: str) -> None:
        self._locale = locale
        rtl = locale == "ar"
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight)
        self.back_button.set_text(translate(locale, "back"), rtl)
        self.title.setText(translate(locale, "hand_title"))
        self.subtitle.setText(translate(locale, "hand_subtitle"))
        self.pipeline_label.setText(translate(locale, "pipeline_ready"))
        self._apply_state()

    def _set_badge(self, text: str, active: bool) -> None:
        self.badge.setText(text)
        self.badge.setProperty("active", active)
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)

    def _apply_state(self) -> None:
        if self._paused:
            self._set_badge(translate(self._locale, "paused_badge"), False)
            self.viewport.set_placeholder(translate(self._locale, "paused_badge"))
            self.error_label.setText("")
            self.status_dot.setStyleSheet(f"color: {COLORS['warning']}; font-size: 9px;")
            self.pause_button.setText(translate(self._locale, "tray_resume"))
            return

        if self._status == "connected":
            self._set_badge(translate(self._locale, "hand_live"), True)
            self.status_dot.setStyleSheet(f"color: {COLORS['accent']}; font-size: 9px;")
            if not self._has_frame:
                self.viewport.set_placeholder(translate(self._locale, "hand_disconnected"))
            self.error_label.setText("")
        elif self._status == "error":
            self._set_badge(translate(self._locale, "hand_unavailable"), False)
            self.status_dot.setStyleSheet(f"color: {COLORS['danger']}; font-size: 9px;")
            self.viewport.set_placeholder(translate(self._locale, "hand_disconnected"))
            self.error_label.setText(self._error or translate(self._locale, "camera_error"))
        else:
            self._set_badge(translate(self._locale, "hand_waiting"), False)
            self.status_dot.setStyleSheet(f"color: {COLORS['dot_off']}; font-size: 9px;")
            self.viewport.set_placeholder(translate(self._locale, "hand_waiting"))
            self.error_label.setText("")
        self.pause_button.setText(
            translate(self._locale, "tray_resume") if self._paused else translate(self._locale, "tray_pause")
        )
