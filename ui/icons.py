"""Minimal monochrome line icons painted in code (1.5px strokes, no tiles)."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ui.styles import COLORS

ICON_STROKE = 1.5


class IconWidget(QWidget):
    """Custom-painted line icon on a transparent background."""

    def __init__(self, kind: str, size: int = 24, accent: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.kind = kind
        # Icons are monochrome by default; the accent parameter is accepted for
        # backwards compatibility but no longer used decoratively.
        self.accent = QColor(accent or COLORS["icon"])
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event) -> None:  # noqa: N802
        _ = event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        s = min(w, h)
        # Center the glyph in the widget.
        painter.translate((w - s) / 2.0, (h - s) / 2.0)

        pen = QPen(self.accent, ICON_STROKE)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        if self.kind == "hand":
            self._draw_hand(painter, s)
        elif self.kind == "mic":
            self._draw_mic(painter, s)
        elif self.kind == "camera":
            self._draw_camera(painter, s)
        elif self.kind == "wave":
            self._draw_wave(painter, s)
        elif self.kind == "tray":
            self._draw_tray(painter, s)
        elif self.kind == "pause":
            self._draw_pause(painter, s)
        elif self.kind == "play":
            self._draw_play(painter, s)
        elif self.kind == "refresh":
            self._draw_refresh(painter, s)
        painter.end()

    def _draw_hand(self, p: QPainter, s: int) -> None:
        path = QPainterPath()
        path.moveTo(s * 0.37, s * 0.58)
        path.lineTo(s * 0.37, s * 0.36)
        path.cubicTo(s * 0.37, s * 0.30, s * 0.44, s * 0.30, s * 0.44, s * 0.36)
        path.lineTo(s * 0.44, s * 0.24)
        path.cubicTo(s * 0.44, s * 0.18, s * 0.51, s * 0.18, s * 0.51, s * 0.24)
        path.lineTo(s * 0.51, s * 0.34)
        path.lineTo(s * 0.51, s * 0.22)
        path.cubicTo(s * 0.51, s * 0.16, s * 0.58, s * 0.16, s * 0.58, s * 0.22)
        path.lineTo(s * 0.58, s * 0.34)
        path.lineTo(s * 0.58, s * 0.27)
        path.cubicTo(s * 0.58, s * 0.21, s * 0.65, s * 0.21, s * 0.65, s * 0.27)
        path.lineTo(s * 0.65, s * 0.55)
        path.cubicTo(s * 0.65, s * 0.71, s * 0.56, s * 0.80, s * 0.44, s * 0.80)
        path.cubicTo(s * 0.35, s * 0.80, s * 0.31, s * 0.74, s * 0.25, s * 0.64)
        path.cubicTo(s * 0.21, s * 0.57, s * 0.28, s * 0.52, s * 0.33, s * 0.58)
        path.closeSubpath()
        p.drawPath(path)

    def _draw_mic(self, p: QPainter, s: int) -> None:
        p.drawRoundedRect(QRectF(s * 0.39, s * 0.16, s * 0.22, s * 0.38), s * 0.11, s * 0.11)
        p.drawArc(QRectF(s * 0.30, s * 0.34, s * 0.40, s * 0.34), 180 * 16, 180 * 16)
        p.drawLine(QPointF(s * 0.50, s * 0.68), QPointF(s * 0.50, s * 0.82))
        p.drawLine(QPointF(s * 0.39, s * 0.82), QPointF(s * 0.61, s * 0.82))

    def _draw_camera(self, p: QPainter, s: int) -> None:
        p.drawRoundedRect(QRectF(s * 0.22, s * 0.34, s * 0.56, s * 0.36), s * 0.09, s * 0.09)
        p.drawEllipse(QPointF(s * 0.50, s * 0.52), s * 0.10, s * 0.10)
        p.drawLine(QPointF(s * 0.32, s * 0.34), QPointF(s * 0.38, s * 0.26))
        p.drawLine(QPointF(s * 0.38, s * 0.26), QPointF(s * 0.52, s * 0.26))

    def _draw_wave(self, p: QPainter, s: int) -> None:
        heights = (0.20, 0.42, 0.66, 0.36, 0.58, 0.24)
        for index, height in enumerate(heights):
            x = s * (0.25 + index * 0.10)
            half = s * height * 0.5
            p.drawLine(QPointF(x, s * 0.5 - half), QPointF(x, s * 0.5 + half))

    def _draw_tray(self, p: QPainter, s: int) -> None:
        p.drawRoundedRect(QRectF(s * 0.24, s * 0.30, s * 0.52, s * 0.40), s * 0.08, s * 0.08)
        p.drawLine(QPointF(s * 0.36, s * 0.58), QPointF(s * 0.64, s * 0.58))
        p.drawLine(QPointF(s * 0.50, s * 0.20), QPointF(s * 0.50, s * 0.44))
        p.drawLine(QPointF(s * 0.42, s * 0.36), QPointF(s * 0.50, s * 0.44))
        p.drawLine(QPointF(s * 0.58, s * 0.36), QPointF(s * 0.50, s * 0.44))

    def _draw_pause(self, p: QPainter, s: int) -> None:
        p.drawLine(QPointF(s * 0.42, s * 0.30), QPointF(s * 0.42, s * 0.70))
        p.drawLine(QPointF(s * 0.58, s * 0.30), QPointF(s * 0.58, s * 0.70))

    def _draw_play(self, p: QPainter, s: int) -> None:
        path = QPainterPath()
        path.moveTo(s * 0.40, s * 0.30)
        path.lineTo(s * 0.68, s * 0.50)
        path.lineTo(s * 0.40, s * 0.70)
        path.closeSubpath()
        p.drawPath(path)

    def _draw_refresh(self, p: QPainter, s: int) -> None:
        p.drawArc(QRectF(s * 0.26, s * 0.26, s * 0.48, s * 0.48), 40 * 16, 280 * 16)
        p.drawLine(QPointF(s * 0.70, s * 0.34), QPointF(s * 0.70, s * 0.46))
        p.drawLine(QPointF(s * 0.70, s * 0.46), QPointF(s * 0.58, s * 0.46))
