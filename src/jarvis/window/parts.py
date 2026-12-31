"""What the dialogs are made of."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QComboBox, QLabel, QVBoxLayout, QWidget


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


class Choice(QComboBox):
    """One that stands among others on a page. It is the page that moves when the wheel is turned here:
    otherwise something would change whenever somebody looks for what is further down."""

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()
