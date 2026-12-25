"""Design tokens and stylesheet for Kova Sync.

Visual direction: a grounded charcoal utility — flat rows and hairlines, one
muted accent reserved for active/focus/error states, no gradients or glows on
surfaces, native-feeling menus and controls, and tabular numerals for status
readouts. Everything is painted in code (no image assets, no new deps).
"""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QWidget


COLORS = {
    "bg": "#111214",
    "bg_alt": "#151619",
    "surface": "#191B1F",
    "surface_hover": "#202329",
    "surface_active": "#262A31",
    "row": "#17191D",
    "input": "#121316",
    "border": "#25282E",
    "hairline": "#23262C",
    "border_hover": "#343943",
    "text": "#ECEDEF",
    "muted": "#9A9EA8",
    "subtle": "#6E7480",
    "faint": "#4B515C",
    # One muted accent, reserved for active state, focus ring and errors.
    "accent": "#7C8AA8",
    "accent_soft": "#A9B4CB",
    "accent_muted": "#2A303D",
    "danger": "#D2655F",
    "warning": "#C9A05C",
    "success": "#7A9A84",
    # Neutral gray for icons; accent is deliberately not used decoratively.
    "icon": "#C5C9D2",
    "dot_off": "#4E545F",
}

# Shared spacing/radius rhythm. Radii are intentionally small: desktop rows,
# not floating dashboard cards.
SPACING = {
    "page_x": 28,
    "page_top": 2,
    "section": 14,
    "panel": 16,
    "card": 16,
    "radius_control": 5,
    "radius_row": 6,
    "radius_field": 4,
    "radius_small": 4,
}

FONT_STACK = '"Segoe UI Variable Text", "Segoe UI", "Inter", "Noto Sans Arabic", sans-serif'

# Dynamic Island tokens: refined obsidian capsule (macOS-style hardware pill).
# Full-radius geometry, ultra-subtle hairline inner border, no gradient or
# shadow. ``radius`` is set well above half the height so the pill is a true
# capsule; the pill paint clamps it to ``min(width, height) / 2``.
ISLAND_STYLE = {
    "height": 36,
    "margin_top": 12,
    "compact_width": 148,
    "paused_width": 172,
    "radius": 18,
    "padding_left": 16,
    "padding_right": 16,
    "fill": "#0A0A0C",
    "border_resting": "#141417",
    "border_active": "#2A2E38",
    "border_error": "#5E3432",
    "label_size": 12,
    "label_weight": 500,
    "label_letter_spacing": 0.4,
    "animation_ms": 220,
    "tick_ms": 33,
    "text_limit": 58,
}

ISLAND_QSS = f"""
QLabel#IslandLabel {{
    color: {COLORS['text']};
    font-size: {ISLAND_STYLE['label_size']}px;
    font-weight: {ISLAND_STYLE['label_weight']};
    background: transparent;
}}
QLabel#IslandBadge {{
    color: {COLORS['muted']};
    font-size: 10px;
    font-weight: 500;
    background: transparent;
    padding-left: 4px;
}}
QPushButton#IslandPauseButton {{
    background: transparent;
    border: none;
    border-radius: 12px;
    color: {COLORS['muted']};
    font-size: 9px;
    padding: 0;
}}
QPushButton#IslandPauseButton:hover {{
    background: {COLORS['surface_hover']};
    color: {COLORS['text']};
}}
"""

APP_STYLESHEET = f"""
* {{
    font-family: {FONT_STACK};
    color: {COLORS["text"]};
    outline: none;
}}
QMainWindow, QDialog {{
    background: {COLORS["bg"]};
}}
QWidget#Page, QWidget#LandingPage, QWidget#ModePage, QWidget#LandingContent {{
    background: transparent;
}}
QLabel {{
    background: transparent;
}}
QLabel#Tagline {{
    color: {COLORS["muted"]};
    font-size: 13px;
}}
QLabel#ChooseMode {{
    color: {COLORS["subtle"]};
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.9px;
}}
QLabel#MutedLabel, QLabel#FooterLabel {{
    color: {COLORS["muted"]};
}}
QLabel#FooterLabel {{
    font-size: 11px;
    color: {COLORS["subtle"]};
}}
QLabel#SmallMuted {{
    color: {COLORS["subtle"]};
    font-size: 11px;
}}
QLabel#CardTitle {{
    font-size: 15px;
    font-weight: 600;
    color: {COLORS["text"]};
}}
QLabel#CardDescription {{
    color: {COLORS["muted"]};
    font-size: 12px;
}}
QLabel#SectionLabel {{
    color: {COLORS["subtle"]};
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 0.8px;
}}
QLabel#ModeTitle {{
    font-size: 18px;
    font-weight: 600;
}}
QLabel#ValueLabel {{
    font-size: 13px;
    font-weight: 400;
    color: {COLORS["text"]};
}}
QLabel#MonoValue {{
    font-size: 13px;
    color: {COLORS["text"]};
}}
QLabel#ErrorLabel {{
    color: {COLORS["danger"]};
    font-size: 12px;
}}
QLabel#HeroTitle {{
    font-size: 38px;
    font-weight: 600;
    color: {COLORS["text"]};
    letter-spacing: -0.3px;
}}
QLabel#StatusBadge {{
    color: {COLORS["muted"]};
    background: transparent;
    border: 1px solid {COLORS["border"]};
    border-radius: {SPACING["radius_small"]}px;
    padding: 3px 8px;
    font-size: 11px;
    font-weight: 500;
}}
QLabel#StatusBadge[active="true"] {{
    color: {COLORS["accent_soft"]};
    border-color: {COLORS["accent"]};
}}
QPushButton {{
    background: {COLORS["surface"]};
    border: 1px solid {COLORS["border"]};
    border-radius: {SPACING["radius_control"]}px;
    padding: 6px 12px;
    color: {COLORS["text"]};
    font-size: 12px;
    font-weight: 500;
}}
QPushButton:hover {{
    background: {COLORS["surface_hover"]};
    border-color: {COLORS["border_hover"]};
}}
QPushButton:pressed {{
    background: {COLORS["surface_active"]};
}}
QPushButton:focus {{
    border-color: {COLORS["accent"]};
}}
QPushButton:disabled {{
    color: {COLORS["faint"]};
    border-color: {COLORS["border"]};
    background: {COLORS["row"]};
}}
QPushButton#GhostButton {{
    background: transparent;
}}
QPushButton#GhostButton:hover {{
    background: {COLORS["surface_hover"]};
}}
QPushButton#AccentButton {{
    background: {COLORS["accent"]};
    border-color: {COLORS["accent"]};
    color: {COLORS["bg"]};
}}
QPushButton#AccentButton:hover {{
    background: {COLORS["accent_soft"]};
    border-color: {COLORS["accent_soft"]};
}}
QPushButton#SubtleButton {{
    background: transparent;
    border-color: transparent;
    color: {COLORS["muted"]};
    padding: 6px 10px;
}}
QPushButton#SubtleButton:hover {{
    color: {COLORS["text"]};
    background: {COLORS["surface_hover"]};
}}
QComboBox {{
    background: {COLORS["surface"]};
    border: 1px solid {COLORS["border"]};
    border-radius: {SPACING["radius_field"]}px;
    padding: 4px 24px 4px 9px;
    min-width: 104px;
    color: {COLORS["text"]};
    font-size: 12px;
    font-weight: 400;
}}
QComboBox:hover {{
    background: {COLORS["surface_hover"]};
    border-color: {COLORS["border_hover"]};
}}
QComboBox:focus {{
    border-color: {COLORS["accent"]};
}}
QComboBox::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox::down-arrow {{
    image: none;
}}
QComboBox QAbstractItemView {{
    background: {COLORS["surface"]};
    border: 1px solid {COLORS["border"]};
    border-radius: {SPACING["radius_field"]}px;
    padding: 4px;
    selection-background-color: {COLORS["surface_hover"]};
    selection-color: {COLORS["text"]};
    outline: none;
}}
QFrame#Card {{
    background: {COLORS["row"]};
    border: 1px solid {COLORS["border"]};
    border-radius: {SPACING["radius_row"]}px;
}}
QFrame#Card:hover {{
    background: {COLORS["surface_hover"]};
    border-color: {COLORS["border_hover"]};
}}
QFrame#Card[pressed="true"] {{
    background: {COLORS["surface_active"]};
}}
QFrame#Panel {{
    background: {COLORS["bg_alt"]};
    border: 1px solid {COLORS["hairline"]};
    border-radius: {SPACING["radius_row"]}px;
}}
QFrame#Tile {{
    background: transparent;
    border: 1px solid {COLORS["hairline"]};
    border-radius: {SPACING["radius_row"]}px;
}}
QFrame#Viewport {{
    background: #0C0D10;
    border: 1px solid {COLORS["border"]};
    border-radius: {SPACING["radius_row"]}px;
}}
QFrame#Hairline {{
    background: {COLORS["hairline"]};
    border: none;
    max-height: 1px;
    min-height: 1px;
}}
QScrollArea {{
    border: none;
    background: transparent;
}}
QScrollBar:vertical {{
    width: 8px;
    background: transparent;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: #2E323A;
    border-radius: 4px;
    min-height: 28px;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QMenu {{
    background: {COLORS["surface"]};
    border: 1px solid {COLORS["border"]};
    padding: 4px;
}}
QMenu::item {{
    padding: 6px 22px 6px 12px;
    border-radius: 3px;
}}
QMenu::item:selected {{
    background: {COLORS["surface_hover"]};
}}
QMenu::separator {{
    height: 1px;
    background: {COLORS["hairline"]};
    margin: 4px 6px;
}}
QToolTip {{
    background: {COLORS["surface"]};
    color: {COLORS["text"]};
    border: 1px solid {COLORS["border"]};
    padding: 3px 6px;
}}
"""


def add_shadow(widget: QWidget, blur: int = 28, y_offset: int = 8, alpha: int = 60) -> QGraphicsDropShadowEffect:
    """Legacy helper kept for compatibility; the redesign does not use shadows."""
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, y_offset)
    effect.setColor(QColor(0, 0, 0, alpha))
    widget.setGraphicsEffect(effect)
    return effect


def apply_tabular_numerals(font: QFont) -> QFont:
    """Enable tabular figures when the font backend supports OpenType features."""
    try:
        if hasattr(font, "setFeature") and hasattr(QFont.Tag, "fromString"):
            font.setFeature(QFont.Tag.fromString("tnum"), 1)
    except Exception:
        pass
    return font


class Backdrop(QWidget):
    """Flat charcoal window backdrop: one solid tone and a 1px top hairline."""

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        _ = event
        painter = QPainter(self)
        rect = self.rect()
        painter.fillRect(rect, QColor(COLORS["bg"]))
        painter.end()
