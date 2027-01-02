"""What the pages and the dialogs are made of."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


def page(title: str = "") -> tuple[QWidget, QVBoxLayout]:
    page = QWidget()
    column = QVBoxLayout(page)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(10)
    if title:
        head = QLabel(title)
        head.setProperty("kind", "title")
        column.addWidget(head)
    return page, column


def words(text: str = "", *, plain: bool = True, dim: bool = False) -> QLabel:
    """A text that may take several lines."""
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText if plain else Qt.TextFormat.RichText)
    label.setOpenExternalLinks(not plain)
    if dim:
        label.setProperty("kind", "dim")
    return label


def heading(text: str) -> QLabel:
    """What the things below it have in common"""
    label = QLabel(text)
    label.setProperty("kind", "name")
    return label


def sign(mark: str, colour: str) -> QLabel:
    """A mark at the beginning of a line. They are all equally wide, so that what comes after them is in one row."""
    label = QLabel(mark)
    label.setStyleSheet(f"color: {colour}")
    label.setFixedWidth(16)
    return label


def small_button(text: str, spoken: str = "") -> QPushButton:
    """One of many on a page. `spoken`: what it does, for whoever does not see what it stands beside."""
    button = QPushButton(text)
    button.setProperty("kind", "small")
    if spoken:
        button.setAccessibleName(spoken)
    return button


def empty(column: QVBoxLayout) -> None:
    """Takes out all that stands in it."""
    while item := column.takeAt(0):
        if old := item.widget():
            # It is gone at once, and not only when Qt has the time for it.
            old.hide()
            old.deleteLater()


# Fields that stand among others on a page. It is the page that moves when the wheel is turned over one of them:
# otherwise something would change whenever somebody looks for what is further down.


class Choice(QComboBox):
    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()


class Whole(QSpinBox):
    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()


class Decimal(QDoubleSpinBox):
    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()
