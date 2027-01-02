"""Colours, type, and the picture that stands for JARVIS."""

import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QGuiApplication,
    QIcon,
    QImage,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication

GROUND = "#080d18"
PANEL = "#0d1525"
RAISED = "#17233b"
LINE = "#293a59"
TEXT = "#e8f0fb"
DIM = "#9bacc8"
CYAN = "#5ad1f5"
BLUE = "#4a7fb5"
AMBER = "#ffb84d"
GREEN = "#5fe0a0"
RED = "#ff8080"

_FAMILIES = ["Yu Gothic UI", "Meiryo UI", "Noto Sans CJK JP", "Segoe UI", "sans-serif"]
CODE_FAMILIES = [
    "Cascadia Mono",
    "Consolas",
    "BIZ UDGothic",
    "MS Gothic",
    "Noto Sans Mono CJK JP",
    "monospace",
]

_MARKS = (Path(__file__).parent / "marks").as_posix()
_STYLE = f"""
QToolTip {{ background: {RAISED}; color: {TEXT}; border: 1px solid {LINE}; padding: 4px; }}
QPushButton, QToolButton {{
    background: {RAISED}; color: {TEXT}; border: 1px solid {LINE}; border-radius: 6px; padding: 7px 16px;
}}
QPushButton:hover, QToolButton:hover {{ border-color: {CYAN}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {LINE}; }}
QPushButton:focus, QToolButton:focus {{ border-color: {CYAN}; }}
QPushButton:disabled, QToolButton:disabled {{ color: #5d6d88; background: {PANEL}; }}
QPushButton[kind="main"] {{ background: {CYAN}; color: #04121c; border-color: {CYAN}; font-weight: 600; }}
QPushButton[kind="main"]:hover {{ background: #86defa; }}
QPushButton[kind="main"]:disabled {{ background: {LINE}; color: {DIM}; border-color: {LINE}; }}
QPushButton[kind="part"] {{ border-radius: 0; padding: 7px 4px; margin: 0; }}
QPushButton[kind="part"]:checked {{ background: {CYAN}; color: #04121c; border-color: {CYAN}; font-weight: 600; }}
QPushButton[kind="tab"] {{
    background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0; color: {DIM};
    padding: 6px 12px;
}}
QPushButton[kind="tab"]:hover {{ color: {TEXT}; }}
QPushButton[kind="tab"]:checked {{ color: {TEXT}; border-bottom-color: {CYAN}; }}
QPushButton[kind="tab"]:focus {{ background: {PANEL}; }}
QToolButton::menu-indicator {{ image: none; }}
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {PANEL}; color: {TEXT}; border: 1px solid {LINE}; border-radius: 6px; padding: 5px 8px;
    selection-background-color: #2b6f92;
}}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: {CYAN};
}}
QLineEdit:disabled, QPlainTextEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    color: #5d6d88;
}}
QTextBrowser[kind="words"], QPlainTextEdit[kind="words"] {{
    background: transparent; border: none; padding: 0;
}}
QFrame[kind="user"] {{ background: #1d3f63; border-radius: 12px; }}
QFrame[kind="jarvis"] {{ background: {PANEL}; border: 1px solid #1c2a45; border-radius: 12px; }}
QFrame[kind="opinion"] {{ background: transparent; border: 1px solid #1c2a45; border-radius: 12px; }}
QFrame[kind="note"] {{ background: transparent; border: 1px dashed {LINE}; border-radius: 12px; }}
QFrame[kind="problem"] {{ background: #2a2213; border: 1px solid #7a5a22; border-radius: 12px; }}
QFrame[kind="rings"] {{ background: #33280f; border: 1px solid {AMBER}; border-radius: 10px; }}
QFrame[kind="rings"] QLabel {{ font-size: 13pt; font-weight: 600; }}
QFrame[kind="code"] {{ background: #060a12; border: 1px solid {LINE}; border-radius: 8px; }}
QFrame[kind="panel"] {{ background: {PANEL}; border: 1px solid #1c2a45; border-radius: 10px; }}
QFrame[kind="line"] {{ background: #1c2a45; }}
QFrame[kind="tile"] {{ background: {PANEL}; border: 1px solid #1c2a45; border-radius: 10px; }}
QFrame[kind="tile"][on="true"] {{ background: #12314a; border-color: #2b6f92; }}
QSlider::groove:horizontal {{ height: 4px; background: {LINE}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {CYAN}; border-radius: 2px; }}
QSlider::sub-page:horizontal:disabled {{ background: {LINE}; }}
QSlider::handle:horizontal {{ background: {TEXT}; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
QSlider::handle:horizontal:disabled {{ background: #5d6d88; }}
QSlider::handle:horizontal:focus {{ background: {CYAN}; }}
QTreeWidget {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 6px; padding: 4px; outline: none; }}
QTreeWidget::item {{ padding: 3px 0; }}
QHeaderView::section {{ background: transparent; color: {DIM}; border: none; padding: 2px 3px; font-size: 9pt; }}
QTreeWidget::item:selected {{ background: {RAISED}; color: {TEXT}; }}
QTreeWidget::indicator {{ width: 14px; height: 14px; border: 1px solid #6b7fa3; border-radius: 4px; background: {PANEL}; }}
QTreeWidget::indicator:checked {{ background: {CYAN}; border-color: {CYAN}; image: url("{_MARKS}/check.svg"); }}
QTreeWidget::indicator:indeterminate {{ background: {BLUE}; border-color: {CYAN}; }}
QLabel[kind="ask"] {{ background: #12314a; border: 1px solid {CYAN}; border-radius: 8px; padding: 6px 12px; font-size: 12pt; }}
QLabel[kind="latest"] {{ background: {PANEL}; border: 1px solid #1c2a45; border-radius: 10px; padding: 7px 12px; }}
QLabel[kind="name"] {{ color: {CYAN}; font-size: 9pt; font-weight: 600; }}
QPushButton[kind="small"] {{ padding: 2px 10px; font-size: 9pt; }}
QComboBox {{ min-width: 180px; }}
QComboBox QLineEdit {{ border: none; padding: 0; background: transparent; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox::down-arrow {{ image: url("{_MARKS}/down.svg"); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {RAISED}; border: 1px solid {LINE}; selection-background-color: {LINE}; }}
QSpinBox, QDoubleSpinBox {{ min-width: 90px; padding-right: 24px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border; width: 22px; border: none; background: transparent;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-position: top right; margin-top: 2px; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-position: bottom right; margin-bottom: 2px; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url("{_MARKS}/up.svg"); width: 11px; height: 11px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url("{_MARKS}/down.svg"); width: 11px; height: 11px; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox:disabled {{ color: #5d6d88; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid #6b7fa3; border-radius: 4px; background: {PANEL}; }}
QCheckBox::indicator:hover, QCheckBox::indicator:focus {{ border-color: {CYAN}; }}
QCheckBox::indicator:checked {{ background: {CYAN}; border-color: {CYAN}; image: url("{_MARKS}/check.svg"); }}
QCheckBox::indicator:disabled {{ border-color: {LINE}; }}
QCheckBox::indicator:checked:disabled {{ background: {LINE}; }}
QMenu {{ background: {RAISED}; border: 1px solid {LINE}; padding: 4px; }}
QMenu::item {{ padding: 7px 22px; border-radius: 4px; }}
QMenu::item:selected {{ background: {LINE}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 8px; }}
QTabWidget::pane {{ border: 1px solid {LINE}; border-radius: 6px; top: -1px; }}
QTabBar::tab {{ background: transparent; color: {DIM}; padding: 9px 20px; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom-color: {CYAN}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QProgressBar {{ background: {RAISED}; border: none; border-radius: 4px; min-height: 8px; max-height: 8px; }}
QProgressBar::chunk {{ background: {CYAN}; border-radius: 4px; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 11px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 2px; }}
QScrollBar::handle {{ background: {LINE}; border-radius: 3px; }}
QScrollBar::handle:vertical {{ min-height: 28px; }}
QScrollBar::handle:horizontal {{ min-width: 28px; }}
QScrollBar::handle:hover {{ background: {BLUE}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    background: none; width: 0; height: 0;
}}
QLabel[kind="title"] {{ font-size: 17pt; font-weight: 600; }}
QLabel[kind="state"] {{ font-size: 15pt; font-weight: 600; }}
QLabel[kind="dim"] {{ color: {DIM}; }}
QLabel[kind="tiny"] {{ color: {DIM}; font-size: 8pt; }}
"""


def dress(app: QApplication) -> None:
    """Makes everything dark, whatever the colours of Windows are."""
    # This way the title bar is dark too.
    QGuiApplication.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    app.setStyle("Fusion")
    font = QFont()
    font.setFamilies(_FAMILIES)
    font.setPointSize(10)
    app.setFont(font)
    palette = QPalette()
    role = QPalette.ColorRole
    for part, colour in (
        (role.Window, GROUND),
        (role.WindowText, TEXT),
        (role.Base, PANEL),
        (role.AlternateBase, RAISED),
        (role.Text, TEXT),
        (role.Button, RAISED),
        (role.ButtonText, TEXT),
        (role.BrightText, RED),
        (role.Highlight, "#2b6f92"),
        (role.HighlightedText, TEXT),
        (role.Accent, CYAN),
        (role.Link, CYAN),
        (role.LinkVisited, CYAN),
        (role.PlaceholderText, "#7385a3"),
        (role.ToolTipBase, RAISED),
        (role.ToolTipText, TEXT),
        (role.Mid, LINE),
        (role.Dark, GROUND),
        (role.Light, LINE),
    ):
        palette.setColor(part, QColor(colour))
    for part in (role.Text, role.ButtonText, role.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, part, QColor("#5d6d88"))
    app.setPalette(palette)
    app.setStyleSheet(_STYLE)
    app.setWindowIcon(icon())


def see_through(colour: QColor | str, alpha: float) -> QColor:
    """The colour, but only so much of it: 0 is nothing, 1 is all."""
    faint = QColor(colour)
    faint.setAlphaF(max(0.0, min(1.0, alpha)))
    return faint


def pen(colour: QColor, width: float, cap: Qt.PenCapStyle = Qt.PenCapStyle.FlatCap) -> QPen:
    return QPen(QBrush(colour), width, Qt.PenStyle.SolidLine, cap)


def paint_core(painter: QPainter, centre: QPointF, radius: float, colour: QColor, light: float) -> None:
    """The light in the middle. `light` goes from 0 to 1."""
    glow = QRadialGradient(centre, radius)
    glow.setColorAt(0.0, see_through("#ffffff", 0.35 + 0.6 * light))
    glow.setColorAt(0.25, see_through(colour, 0.45 + 0.5 * light))
    glow.setColorAt(0.7, see_through(colour, 0.10 + 0.25 * light))
    glow.setColorAt(1.0, see_through(colour, 0.0))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(glow))
    painter.drawEllipse(centre, radius, radius)
    painter.setBrush(Qt.BrushStyle.NoBrush)


def paint_arc(painter: QPainter, centre: QPointF, radius: float, begin: float, length: float) -> None:
    """A part of a circle with the pen of the painter; in degrees, clockwise from the top."""
    around = QRectF(centre.x() - radius, centre.y() - radius, 2 * radius, 2 * radius)
    painter.drawArc(around, round((90 - begin) * 16), round(-length * 16))


def picture(size: int) -> QImage:
    """JARVIS as an icon."""
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    centre, colour = QPointF(size / 2, size / 2), QColor(CYAN)
    painter.setPen(QPen(QColor(LINE), size / 64))
    painter.setBrush(QColor(GROUND))
    painter.drawEllipse(centre, size * 0.485, size * 0.485)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(pen(colour, size / 14))
    for begin in range(15, 360, 120):
        paint_arc(painter, centre, size * 0.38, begin, 90)
    paint_core(painter, centre, size * 0.27, colour, 0.9)
    painter.end()
    return image


def icon() -> QIcon:
    made = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        made.addPixmap(QPixmap.fromImage(picture(size)))
    return made


def save_icon(file: Path) -> None:
    """For what Windows shows by itself, such as the icon on the desktop."""
    file.parent.mkdir(parents=True, exist_ok=True)
    if not picture(256).save(str(file), "ICO"):  # type: ignore[call-overload]
        raise OSError(f"{file} を書けません")


def wave(angle: float) -> float:
    """Goes gently up and down between 0 and 1 as the angle, in degrees, goes round."""
    return 0.5 - 0.5 * math.cos(math.radians(angle))
