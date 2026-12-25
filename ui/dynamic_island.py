"""Kova Dynamic Island: a lightweight floating status pill.

A borderless, always-on-top, non-focus-stealing pill centered at the top of the
active monitor. It reflects Voice Tracking state (Listening, Paused,
Processing, Executing, Success, Error), restores the main window on click, and
offers a quick pause/resume toggle without stealing keyboard focus.

Visual direction (macOS-style Dynamic Island):
- Deep obsidian capsule (``#0A0A0C``) with full-radius geometry and an
  ultra-subtle hairline inner border (``rgba(255, 255, 255, 0.08)``). No
  shadows, glows or loud gradients; the pill is painted directly in code.
- Smooth ease-out width morphing between compact (Listening/Paused) and
  expanded (Processing/Executing/Success/Error) states.
- Restrained live feedback: compact equalizer bars while Listening, a terse
  spinner/pulse while Processing/Executing, and a short accent tick/dot before
  Success/Error settle back to the compact pill.

Performance notes:
- No ``QGraphicsBlurEffect`` or drop-shadow effects are used on the translucent
  window; the pill and indicator are painted directly with cached QColor/QPen
  objects so no per-frame shadow recalc happens.
- The animation timer is a ``Qt.TimerType.PreciseTimer`` at ~30 fps (33 ms) and
  only runs while the island is visible in an animated state (Listening,
  Processing, Executing). It stops completely when Paused, Success/Error and
  hidden.
- The indicator repaints only its small region rather than the whole pill.
- Geometry transitions are short (~220 ms, ``OutCubic``) and never start a
  duplicate animation when the target rect is unchanged.
"""

from __future__ import annotations

import math
import sys
import threading
import time

from PySide6.QtCore import (
    QEasingCurve,
    QPropertyAnimation,
    QRect,
    Qt,
    QThread,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QGuiApplication,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from locales.translations import locale_meta, translate
from ui.styles import COLORS, ISLAND_QSS, ISLAND_STYLE

# State names kept as plain strings so they are easy to log and test.
LISTENING = "listening"
PAUSED = "paused"
PROCESSING = "processing"
EXECUTING = "executing"
SUCCESS = "success"
ERROR = "error"

VALID_STATES = (LISTENING, PAUSED, PROCESSING, EXECUTING, SUCCESS, ERROR)

ISLAND_HEIGHT = ISLAND_STYLE["height"]
ISLAND_MARGIN_TOP = ISLAND_STYLE["margin_top"]
COMPACT_WIDTH = ISLAND_STYLE["compact_width"]
ANIMATION_MS = ISLAND_STYLE["animation_ms"]
TICK_MS = ISLAND_STYLE["tick_ms"]
TEXT_LIMIT = ISLAND_STYLE["text_limit"]

# Minimum interval between accepted audio-level/state updates from workers.
AUDIO_LEVEL_MIN_INTERVAL_S = 0.033


def _truncate(text: str, limit: int = TEXT_LIMIT) -> str:
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


class IslandIndicator(QWidget):
    """Small painted indicator: equalizer, paused bars, pulse/spinner or status dot."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(22, 22)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._mode = LISTENING
        self._phase = 0.0
        self._level = 0.0
        # Reused pens/colors avoid per-frame allocations. The muted accent is
        # reserved for the active (listening/processing/executing) ink; success
        # uses a restrained muted green tick and errors a muted red dot.
        self._pen_wave = self._make_pen(COLORS["accent"], 1.7)
        self._pen_paused = self._make_pen(COLORS["muted"], 1.8)
        self._pen_spinner = self._make_pen(COLORS["accent"], 1.6)
        self._pen_success = self._make_pen(COLORS["success"], 1.8)
        self._pen_error = self._make_pen(COLORS["danger"], 2.0)
        self._dot_color = QColor(COLORS["muted"])
        self._accent_color = QColor(COLORS["accent"])
        self._pulse_color = QColor(COLORS["muted"])

    @staticmethod
    def _make_pen(color: str, width: float) -> QPen:
        pen = QPen(QColor(color), width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        return pen

    def set_mode(self, mode: str) -> None:
        if mode == self._mode:
            return
        self._mode = mode
        self.update()

    def set_phase(self, phase: float) -> None:
        self._phase = phase
        # Only the indicator repaints each animation tick, not the whole pill.
        self.update()

    def set_level(self, level: float) -> None:
        """Accept a normalized 0..1 audio level (throttled by the island)."""
        self._level = max(0.0, min(1.0, float(level)))
        if self._mode == LISTENING:
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        _ = event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0

        if self._mode == LISTENING:
            # Four slim equalizer bars driven by a smooth sine wave + live level.
            painter.setPen(self._pen_wave)
            energy = 0.45 + 0.55 * self._level
            for index in range(4):
                offset = math.sin(self._phase + index * 0.85) * 0.5 + 0.5
                bar = (3.0 + offset * 9.5) * energy
                x = cx - 6.6 + index * 4.4
                painter.drawLine(int(x), int(cy - bar / 2), int(x), int(cy + bar / 2))
        elif self._mode == PAUSED:
            painter.setPen(self._pen_paused)
            painter.drawLine(int(cx - 3), int(cy - 5), int(cx - 3), int(cy + 5))
            painter.drawLine(int(cx + 3), int(cy - 5), int(cx + 3), int(cy + 5))
        elif self._mode == PROCESSING:
            # Breathing pulse dot: a soft dot with a faint outer ring.
            pulse = 0.5 + 0.5 * math.sin(self._phase * 1.6)
            painter.setPen(Qt.PenStyle.NoPen)
            outer = QColor(self._pulse_color)
            outer.setAlpha(int(50 + 70 * pulse))
            painter.setBrush(outer)
            painter.drawEllipse(int(cx - 5), int(cy - 5), 10, 10)
            painter.setBrush(self._accent_color)
            painter.drawEllipse(int(cx - 2), int(cy - 2), 4, 4)
        elif self._mode == EXECUTING:
            # Crisp minimal rotating spinner arc (distinct from Success tick).
            painter.setPen(self._pen_spinner)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            rect = self.rect().adjusted(4, 4, -4, -4)
            start = int((-(self._phase * 180.0) % 360) * 16)
            painter.drawArc(rect, start, 230 * 16)
        elif self._mode == SUCCESS:
            # Restrained accent tick.
            painter.setPen(self._pen_success)
            painter.drawLine(int(cx - 5), int(cy), int(cx - 1), int(cy + 4))
            painter.drawLine(int(cx - 1), int(cy + 4), int(cx + 6), int(cy - 4))
        elif self._mode == ERROR:
            # Restrained accent dot with a short stem.
            painter.setPen(self._pen_error)
            painter.drawLine(int(cx), int(cy - 5), int(cx), int(cy + 1))
            painter.drawPoint(int(cx), int(cy + 5))
        else:
            painter.setBrush(self._dot_color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(int(cx - 3), int(cy - 3), 6, 6)
        painter.end()


class DynamicIsland(QWidget):
    """Floating pill window with thread-safe, throttled state updates."""

    restore_requested = Signal()
    pause_toggled = Signal()
    state_requested = Signal(str, str, str)
    audio_level_changed = Signal(float)

    _instance: "DynamicIsland | None" = None

    # ------------------------------------------------------------------ setup
    def __init__(self, parent=None) -> None:
        existing = DynamicIsland._instance
        if existing is not None and existing is not self:
            try:
                existing.objectName()
            except RuntimeError:
                DynamicIsland._instance = None
            else:
                raise RuntimeError("DynamicIsland is a single-instance window; use DynamicIsland.instance().")

        super().__init__(parent)
        DynamicIsland._instance = self

        self._state = LISTENING
        self._paused = False
        self._locale = "en"
        self._detail = ""
        self._target_width = COMPACT_WIDTH
        self._expanded = False
        self._phase = 0.0
        self._resolved_text = ""
        self._last_audio_level_ts = 0.0
        self._pending_audio_level: float | None = None
        self._last_audio_level = 0.0

        # Cache static paint resources (deep obsidian fill, hairline border;
        # no gradient/glass highlight or shadow).
        self._fill = QColor(ISLAND_STYLE["fill"])
        self._border_resting = QColor(ISLAND_STYLE["border_resting"])
        self._border_active = QColor(ISLAND_STYLE["border_active"])
        self._border_error = QColor(ISLAND_STYLE["border_error"])
        # Ultra-subtle inner hairline (rgba(255, 255, 255, 0.08)).
        self._inner_hairline = QColor(255, 255, 255, 20)
        self._last_paint_state = None

        self.setObjectName("DynamicIsland")
        self.setWindowTitle("Kova Sync Dynamic Island")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedHeight(ISLAND_HEIGHT)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(
            ISLAND_STYLE["padding_left"], 0, ISLAND_STYLE["padding_right"], 0
        )
        layout.setSpacing(8)

        self.indicator = IslandIndicator(self)
        layout.addWidget(self.indicator)

        self.label = QLabel("", self)
        self.label.setObjectName("IslandLabel")
        self.label.setStyleSheet(ISLAND_QSS)
        self.label.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self.label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.label, 1)

        # Routing status badge shown next to the Listening/activity label
        # (e.g. "Offline · Local", "Online · Gemini", "Fallback · Local (timeout)").
        self.badge = QLabel("", self)
        self.badge.setObjectName("IslandBadge")
        self.badge.setStyleSheet(ISLAND_QSS)
        self.badge.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
        self.badge.setVisible(False)
        layout.addWidget(self.badge)

        self.pause_button = QPushButton(self)
        self.pause_button.setObjectName("IslandPauseButton")
        self.pause_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.pause_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pause_button.setFixedSize(24, 24)
        self.pause_button.setStyleSheet(ISLAND_QSS)
        self.pause_button.clicked.connect(self._on_pause_clicked)
        layout.addWidget(self.pause_button)

        # Animation timer: precise timing, only active during animations.
        self._anim_timer = QTimer(self)
        self._anim_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._anim_timer.setInterval(TICK_MS)
        self._anim_timer.timeout.connect(self._tick)

        self._settle_timer = QTimer(self)
        self._settle_timer.setSingleShot(True)
        self._settle_timer.timeout.connect(self._settle)

        self._geometry_anim = QPropertyAnimation(self, b"geometry", self)
        self._geometry_anim.setDuration(ANIMATION_MS)
        self._geometry_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self.state_requested.connect(self._apply_state_request)
        self.audio_level_changed.connect(self._apply_audio_level)

        self.resize(COMPACT_WIDTH, ISLAND_HEIGHT)
        self.retranslate(self._locale)
        self._apply_state_request(LISTENING, "", "")

    # ----------------------------------------------------------- single-instance
    @classmethod
    def instance(cls, parent=None) -> "DynamicIsland":
        existing = cls._instance
        if existing is not None:
            try:
                existing.objectName()
            except RuntimeError:
                cls._instance = None
            else:
                return existing
        return cls(parent)

    @classmethod
    def reset_instance(cls) -> None:
        """Test helper: drop the singleton reference."""
        instance = cls._instance
        cls._instance = None
        if instance is not None:
            try:
                instance.close()
                instance.deleteLater()
            except RuntimeError:
                pass

    # ------------------------------------------------------------------ public
    @property
    def state(self) -> str:
        return self._state

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def current_text(self) -> str:
        return self.label.text()

    @property
    def routing_badge(self) -> str:
        return self.badge.text()

    def set_routing_badge(self, text: str) -> None:
        """Set the small routing status badge next to the activity label."""
        value = " ".join(str(text or "").split())
        changed = value != self.badge.text()
        self.badge.setText(value)
        self.badge.setVisible(bool(value))
        if value:
            self._apply_direction_for_text(value)
        if changed:
            self._expand_for_state(self._state, self._resolve_text(self._state, self._raw_text(), self._detail))

    @property
    def is_expanded(self) -> bool:
        return self._expanded

    @property
    def audio_level(self) -> float:
        return self._last_audio_level

    def set_locale(self, locale: str) -> None:
        self._locale = locale or "en"
        rtl = bool(locale_meta(self._locale).get("rtl"))
        self.setLayoutDirection(
            Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight
        )
        self._apply_state_request(self._state, self._raw_text(), self._detail)

    def retranslate(self, locale: str) -> None:
        self._locale = locale or "en"
        self.pause_button.setToolTip(
            translate(self._locale, "island_resume" if self._paused else "island_pause")
        )
        self._apply_state_request(self._state, self._raw_text(), self._detail)
        if self.badge.text():
            self._apply_direction_for_text(self.badge.text())

    def set_state(self, state: str, text: str = "", detail: str = "") -> None:
        """Thread-safe state update; safe to call from worker threads."""
        state = state if state in VALID_STATES else LISTENING
        app = QApplication.instance()
        if app is None or QThread.currentThread() is self.thread():
            self._apply_state_request(state, text, detail)
        else:
            self.state_requested.emit(state, text, detail)

    def set_audio_level(self, level: float) -> None:
        """Thread-safe, throttled audio-level update for the waveform."""
        now = time.monotonic()
        if now - self._last_audio_level_ts < AUDIO_LEVEL_MIN_INTERVAL_S:
            # Drop intermediate samples; UI stays responsive under voice load.
            self._pending_audio_level = level
            return
        self._last_audio_level_ts = now
        self._pending_audio_level = None
        app = QApplication.instance()
        if app is None or QThread.currentThread() is self.thread():
            self._apply_audio_level(level)
        else:
            self.audio_level_changed.emit(float(level))

    def show_island(self, state: str = LISTENING) -> None:
        self.set_state(state)
        self.reposition()
        self.show()
        self._raise_no_activate()
        self._sync_timers()

    def hide_island(self) -> None:
        self._anim_timer.stop()
        self._settle_timer.stop()
        self._geometry_anim.stop()
        self.hide()

    def reposition(self) -> None:
        """Center the pill at the top of the active monitor (DPI-aware)."""
        screen = self._active_screen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        width = max(COMPACT_WIDTH, self._target_width if self._expanded else self.width())
        width = min(width, max(COMPACT_WIDTH, avail.width() - 24))
        x = avail.x() + (avail.width() - width) // 2
        y = avail.y() + ISLAND_MARGIN_TOP
        rect = QRect(x, y, width, ISLAND_HEIGHT)
        if self._geometry_anim.state() == QPropertyAnimation.State.Running:
            self._geometry_anim.stop()
        self.setGeometry(rect)

    # ------------------------------------------------------------- state logic
    def _raw_text(self) -> str:
        return getattr(self, "_resolved_text", "")

    def _apply_state_request(
        self, state: str, text: str = "", detail: str = ""
    ) -> None:
        state = state if state in VALID_STATES else LISTENING
        self._settle_timer.stop()

        if state == PAUSED:
            self._paused = True
        elif state in {LISTENING, PROCESSING, EXECUTING}:
            self._paused = False

        new_detail = detail or ""
        new_raw_text = text or ""
        resolved = self._resolve_text(state, text, detail)
        changed = (
            state != self._state
            or resolved != self.label.text()
            or new_detail != self._detail
            or new_raw_text != self._resolved_text
        )

        self._state = state
        self._detail = new_detail
        self._resolved_text = new_raw_text

        if changed:
            self.label.setText(resolved)
            self.indicator.set_mode(state)
            button_text = "▶" if self._paused else "❚❚"
            if self.pause_button.text() != button_text:
                self.pause_button.setText(button_text)
            self.pause_button.setToolTip(
                translate(self._locale, "island_resume" if self._paused else "island_pause")
            )
            self._apply_direction_for_text(resolved)
            self._expand_for_state(state, resolved)
            # Repaint only the pill background/border, not the child indicator
            # (which repaints itself), and only when its visual state changed.
            if state != self._last_paint_state:
                self._last_paint_state = state
                self.update()

        if state == SUCCESS:
            self._settle_timer.start(2200)
        elif state == ERROR:
            self._settle_timer.start(3000)

        self._sync_timers()

    def _resolve_text(self, state: str, text: str, detail: str) -> str:
        if text:
            return _truncate(text)
        if state == LISTENING:
            return translate(self._locale, "island_listening")
        if state == PAUSED:
            return translate(self._locale, "island_paused")
        if state == PROCESSING:
            return translate(self._locale, "island_processing")
        if state == EXECUTING:
            return _truncate(translate(self._locale, "island_executing", target=detail or text or ""))
        if state == SUCCESS:
            if detail:
                return _truncate(translate(self._locale, "island_success", detail=detail))
            return _truncate(translate(self._locale, "island_success", detail=""))
        if state == ERROR:
            return _truncate(detail or translate(self._locale, "island_error"))
        return ""

    def _apply_direction_for_text(self, text: str) -> None:
        # Keep Latin/technical tokens readable inside Arabic UI while still
        # letting the label follow the locale direction.
        _ = text
        rtl = bool(locale_meta(self._locale).get("rtl"))
        self.label.setLayoutDirection(
            Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight
        )

    def _expand_for_state(self, state: str, text: str) -> None:
        compact = state in {LISTENING, PAUSED}
        self._expanded = not compact
        badge_width = self._badge_width()
        if compact:
            width = COMPACT_WIDTH if state == LISTENING else ISLAND_STYLE["paused_width"]
            width = width + badge_width
        else:
            # Capsule: balanced horizontal padding + generous room for the
            # indicator, terse label, badge and pause control.
            width = max(212, min(420, 128 + len(text) * 7 + badge_width))
        self._target_width = width
        self._animate_to(width)

    def _badge_width(self) -> int:
        """Extra pill width needed for the routing badge (0 when hidden)."""
        if not self.badge.text():
            return 0
        return max(0, self.badge.sizeHint().width() + 6)

    def _animate_to(self, width: int) -> None:
        screen = self._active_screen()
        if screen is None:
            if self.width() != width:
                self.resize(width, ISLAND_HEIGHT)
            return
        avail = screen.availableGeometry()
        width = min(width, max(COMPACT_WIDTH, avail.width() - 24))
        x = avail.x() + (avail.width() - width) // 2
        y = avail.y() + ISLAND_MARGIN_TOP
        target = QRect(x, y, width, ISLAND_HEIGHT)
        if not self.isVisible():
            # Avoid animating while hidden; apply instantly.
            if self.geometry() != target:
                self.setGeometry(target)
            return
        if self.geometry() == target:
            return
        self._geometry_anim.stop()
        self._geometry_anim.setStartValue(self.geometry())
        self._geometry_anim.setEndValue(target)
        self._geometry_anim.start()

    def _apply_audio_level(self, level: float) -> None:
        self._last_audio_level = max(0.0, min(1.0, float(level)))
        self.indicator.set_level(self._last_audio_level)

    def _settle(self) -> None:
        if self._state not in {SUCCESS, ERROR}:
            return
        target = PAUSED if self._paused else LISTENING
        self._apply_state_request(target, "", "")

    def _sync_timers(self) -> None:
        animate = self.isVisible() and self._state in {LISTENING, PROCESSING, EXECUTING}
        if animate and not self._anim_timer.isActive():
            self._anim_timer.start()
        elif not animate and self._anim_timer.isActive():
            self._anim_timer.stop()

    def _tick(self) -> None:
        # Flush a throttled audio level if one arrived since the last tick.
        if self._pending_audio_level is not None:
            pending = self._pending_audio_level
            self._pending_audio_level = None
            self._last_audio_level_ts = time.monotonic()
            self._apply_audio_level(pending)
        self._phase += 0.17
        self.indicator.set_phase(self._phase)

    # --------------------------------------------------------------- geometry
    @staticmethod
    def _active_screen():
        app = QGuiApplication.instance()
        if app is None:
            return None
        try:
            screen = app.screenAt(QCursor.pos())
        except Exception:
            screen = None
        return screen or app.primaryScreen()

    # ----------------------------------------------------------------- events
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.reposition()
        self._apply_windows_no_activate()
        self._sync_timers()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._anim_timer.stop()
        self._settle_timer.stop()
        self._geometry_anim.stop()
        super().hideEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.restore_requested.emit()
        super().mouseReleaseEvent(event)

    def _on_pause_clicked(self) -> None:
        self.pause_toggled.emit()

    def _raise_no_activate(self) -> None:
        """Keep the pill above other windows without activating it."""
        self.raise_()
        self._apply_windows_no_activate()

    def _apply_windows_no_activate(self) -> None:
        if not sys.platform.startswith("win"):
            return
        try:
            import ctypes

            hwnd = int(self.winId())
            gwl_exstyle = -20
            ws_ex_noactivate = 0x08000000
            ws_ex_toolwindow = 0x00000080
            user32 = ctypes.windll.user32
            user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
            user32.GetWindowLongW.restype = ctypes.c_long
            user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
            user32.SetWindowLongW.restype = ctypes.c_long
            style = user32.GetWindowLongW(hwnd, gwl_exstyle)
            new_style = style | ws_ex_noactivate | ws_ex_toolwindow
            if new_style != style:
                user32.SetWindowLongW(hwnd, gwl_exstyle, new_style)
        except Exception:
            # Windows API tweaks are best-effort; Qt flags remain the baseline.
            pass

    def closeEvent(self, event) -> None:  # noqa: N802
        self._anim_timer.stop()
        self._settle_timer.stop()
        self._geometry_anim.stop()
        if DynamicIsland._instance is self:
            DynamicIsland._instance = None
        super().closeEvent(event)

    # ------------------------------------------------------------------ paint
    def paintEvent(self, event) -> None:  # noqa: N802
        _ = event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Leave a 1 px inset so the outer hairline stays crisp and anti-aliased.
        rect = self.rect().adjusted(1, 1, -1, -1)
        # Full-radius capsule: clamp the token radius to half the short side so
        # the ends are perfect semicircles at any width/height.
        radius = min(ISLAND_STYLE["radius"], rect.height() / 2.0, rect.width() / 2.0)

        # Deep obsidian fill, no gradient/glow/shadow.
        painter.setBrush(self._fill)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(rect, radius, radius)

        # Ultra-subtle inner hairline (rgba(255, 255, 255, 0.08)).
        inner = rect.adjusted(1, 1, -1, -1)
        inner_radius = max(0.0, radius - 1.0)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        hairline_pen = QPen(self._inner_hairline, 1.0)
        hairline_pen.setCosmetic(True)
        painter.setPen(hairline_pen)
        painter.drawRoundedRect(inner, inner_radius, inner_radius)

        # State-tinted outer edge: quiet resting edge, muted accent while
        # active, muted red for errors. Kept to 1 px so the pill stays quiet.
        if self._state == ERROR:
            border = self._border_error
        elif self._state in {PROCESSING, EXECUTING}:
            border = self._border_active
        else:
            border = self._border_resting
        edge_pen = QPen(border, 1.0)
        edge_pen.setCosmetic(True)
        painter.setPen(edge_pen)
        painter.drawRoundedRect(rect, radius, radius)
        painter.end()
