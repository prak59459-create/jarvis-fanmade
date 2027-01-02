"""The folders into which the user lets JARVIS."""

from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..pc.folders import KNOWN


class FolderList(QWidget):
    """Those that everybody has, to be ticked, and below them whatever else was chosen."""

    def __init__(self) -> None:
        super().__init__()
        self._known = {id: QCheckBox(names[0]) for id, names in KNOWN.items()}
        known = QGridLayout()
        known.setHorizontalSpacing(18)
        for number, box in enumerate(self._known.values()):
            known.addWidget(box, number // 3, number % 3)
        known.setColumnStretch(3, 1)
        self._others: list[str] = []
        self._rows = QVBoxLayout()
        self._rows.setSpacing(4)
        more = QPushButton("ほかのフォルダを足す…")
        more.clicked.connect(self._ask)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        column.addLayout(known)
        column.addLayout(self._rows)
        column.addWidget(more, 0, Qt.AlignmentFlag.AlignLeft)

    def chosen(self) -> tuple[str, ...]:
        return (*(id for id, box in self._known.items() if box.isChecked()), *self._others)

    def choose(self, folders: tuple[str, ...]) -> None:
        for id, box in self._known.items():
            box.setChecked(id in folders)
        self._others = [folder for folder in folders if folder not in KNOWN]
        self._show()

    def _show(self) -> None:
        while row := self._rows.takeAt(0):
            if widget := row.widget():
                widget.deleteLater()
        for folder in self._others:
            line = QWidget()
            row_ = QHBoxLayout(line)
            row_.setContentsMargins(0, 0, 0, 0)
            name = QLabel(folder)
            name.setTextFormat(Qt.TextFormat.PlainText)
            name.setWordWrap(True)
            away = QPushButton("外す")
            away.setProperty("kind", "small")
            away.setAccessibleName(f"{folder} を外す")
            away.clicked.connect(partial(self._remove, folder))
            row_.addWidget(name, 1)
            row_.addWidget(away)
            self._rows.addWidget(line)

    def _remove(self, folder: str) -> None:
        self._others.remove(folder)
        self._show()

    def _ask(self) -> None:
        if chosen := QFileDialog.getExistingDirectory(self, "JARVIS に使わせるフォルダ"):
            self.add(str(Path(chosen)))

    def add(self, folder: str) -> None:
        if folder not in self._others:
            self._others.append(folder)
            self._show()
