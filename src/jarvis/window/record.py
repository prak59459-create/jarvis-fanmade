"""What JARVIS has done, and a way to take it back."""

from collections.abc import Sequence
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from ..core.events import Outcome
from ..gateway.record import Entry
from .column import Column
from .look import AMBER, DIM, GREEN

_MARKS = {
    Outcome.DONE: ("✓", GREEN, ""),
    Outcome.FAILED: ("✗", AMBER, "できませんでした"),
    Outcome.STOPPED: ("–", DIM, "途中で止めました"),
}
_NOTHING = "まだ何もしていません。JARVIS が操作したことは、すべてここに残ります。"


class RecordPage(QWidget):
    # The number of what is to be taken back
    takes_back = Signal(int)
    cleared = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._words = QLabel(_NOTHING)
        self._words.setProperty("kind", "dim")
        self._words.setWordWrap(True)
        self._clear = QPushButton("記録を消す…")
        self._clear.setProperty("kind", "small")
        self._clear.clicked.connect(self._ask)
        head = QHBoxLayout()
        head.addWidget(self._words, 1)
        head.addWidget(self._clear, 0, Qt.AlignmentFlag.AlignTop)
        self._list = Column(0, 0, 10, 8, spacing=0)
        self._shown: Sequence[tuple[Entry, bool]] = ()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 4, 0, 0)
        column.setSpacing(8)
        column.addLayout(head)
        column.addWidget(self._list, 1)
        self._clear.hide()

    def show_entries(self, entries: Sequence[tuple[Entry, bool]]) -> None:
        if entries == self._shown:
            return
        self._shown = entries
        self._words.setText("JARVIS が操作したことです。新しいものが上です。" if entries else _NOTHING)
        self._clear.setVisible(bool(entries))
        at = self._list.verticalScrollBar().value()
        self._list.clear()
        day = None
        for entry, can_undo in entries:
            when = datetime.fromtimestamp(entry.at)
            if when.date() != day:
                day = when.date()
                title = QLabel(f"{day.month}月{day.day}日（{'月火水木金土日'[day.weekday()]}）")
                title.setProperty("kind", "name")
                title.setContentsMargins(0, 8, 0, 4)
                self._list.put(title)
            self._list.put(self._line(entry, when, can_undo))
        self._list.settle()
        self._list.verticalScrollBar().setValue(at)

    def _line(self, entry: Entry, when: datetime, can_undo: bool) -> QWidget:
        mark, colour, how = _MARKS[entry.outcome]
        line = QFrame()
        row = QHBoxLayout(line)
        row.setContentsMargins(0, 5, 0, 5)
        row.setSpacing(10)
        at = QLabel(f"{when:%H:%M}")
        at.setProperty("kind", "dim")
        sign = QLabel(mark)
        sign.setStyleSheet(f"color: {colour}")
        what = QLabel(entry.what)
        what.setWordWrap(True)
        what.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        why = "、".join(
            part
            for part in (
                f"「{entry.wish}」" if entry.wish else "画面で操作",
                "確認済み" if entry.agreed else "",
                f"{how}: {entry.said}" if how and entry.said else how,
            )
            if part
        )
        about = QLabel(why)
        about.setProperty("kind", "dim")
        about.setWordWrap(True)
        about.setTextFormat(Qt.TextFormat.PlainText)
        what.setTextFormat(Qt.TextFormat.PlainText)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(what)
        words.addWidget(about)
        for part in (at, sign):
            row.addWidget(part, 0, Qt.AlignmentFlag.AlignTop)
        row.addLayout(words, 1)
        if can_undo:
            undo = QPushButton("元に戻す")
            undo.setProperty("kind", "small")
            undo.setAccessibleName(f"{entry.what}を元に戻す")
            undo.clicked.connect(lambda: self.takes_back.emit(entry.id))
            row.addWidget(undo, 0, Qt.AlignmentFlag.AlignVCenter)
        return line

    def _ask(self) -> None:
        box = QMessageBox(self)
        box.setText("操作の記録を全部消しますか？ 元に戻すことも、できなくなります。")
        yes = box.addButton("消す", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("やめる", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is yes:
            self.cleared.emit()
