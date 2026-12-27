"""Things one below the other. New ones come in at the bottom."""

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QScrollArea, QVBoxLayout, QWidget


class Column(QScrollArea):
    """It is as wide as there is room, and what is too high for it can be scrolled."""

    def __init__(self, left: int, top: int, right: int, bottom: int, *, spacing: int) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._margins, self._spacing = (left, top, right, bottom), spacing
        self.clear()

    def clear(self) -> None:
        inner = QWidget()
        self._column = QVBoxLayout(inner)
        self._column.setContentsMargins(*self._margins)
        self._column.setSpacing(self._spacing)
        self._column.addStretch(1)
        self.setWidget(inner)

    def put(self, thing: QWidget, side: Qt.AlignmentFlag = Qt.AlignmentFlag(0)) -> None:  # noqa: B008
        self._column.insertWidget(self._column.count() - 1, thing, 0, side)
        # Otherwise it is shown, and gets its place, a moment later.
        thing.show()

    def settle(self) -> None:
        """Gives everything its place now.

        Left alone, Qt first squeezes the new thing into the old height, paints
        that, and only then makes room.
        """
        self._column.activate()
        QCoreApplication.sendEvent(self, QEvent(QEvent.Type.LayoutRequest))
