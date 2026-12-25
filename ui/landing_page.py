"""Landing page: a quiet utility header and two flat mode rows."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from locales.translations import translate
from ui.components import ModeCard
from ui.styles import SPACING


class Hairline(QFrame):
    """One-pixel subtle divider."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Hairline")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFixedHeight(1)


class LandingPage(QWidget):
    """Start screen: title, terse status line, mode rows, and footer."""

    mode_selected = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("LandingPage")
        self._locale = "en"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        outer.addWidget(scroll)

        content = QWidget()
        content.setObjectName("LandingContent")
        content.setStyleSheet("QWidget#LandingContent { background: transparent; }")
        scroll.setWidget(content)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(SPACING["page_x"], 20, SPACING["page_x"], 0)
        layout.setSpacing(0)

        self.title = QLabel("Kova Sync")
        self.title.setObjectName("HeroTitle")
        self.title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.title)
        layout.addSpacing(4)

        self.tagline = QLabel()
        self.tagline.setObjectName("Tagline")
        self.tagline.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.tagline.setWordWrap(True)
        layout.addWidget(self.tagline)
        layout.addSpacing(40)

        self.choose_mode = QLabel()
        self.choose_mode.setObjectName("ChooseMode")
        self.choose_mode.setAlignment(Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.choose_mode)
        layout.addSpacing(8)

        divider = Hairline()
        layout.addWidget(divider)
        layout.addSpacing(10)

        rows = QHBoxLayout()
        rows.setSpacing(16)
        self.hand_card = ModeCard("hand", "hand", "Hand Tracking", "")
        self.voice_card = ModeCard("voice", "mic", "Voice Tracking", "")
        self._cards = [self.hand_card, self.voice_card]
        for card in self._cards:
            card.clicked.connect(self.mode_selected.emit)
            rows.addWidget(card, 1)
        layout.addLayout(rows)
        layout.addStretch(1)

        self._content = content
        self._scroll = scroll
        self.retranslate(self._locale)

    def retranslate(self, locale: str) -> None:
        self._locale = locale
        rtl = locale == "ar"
        # Mirror the entire scroll viewport, not its inner vertical layout: setting
        # Qt.LayoutDirection propagates through the page and its mode rows.
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight)
        self.title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.tagline.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.choose_mode.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.tagline.setText(translate(locale, "tagline"))
        self.choose_mode.setText(translate(locale, "choose_mode"))
        self.hand_card.set_content(
            translate(locale, "hand_title"),
            translate(locale, "hand_description"),
        )
        self.voice_card.set_content(
            translate(locale, "voice_title"),
            translate(locale, "voice_description"),
        )
