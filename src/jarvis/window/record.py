"""What JARVIS has done, with a way to take it back, and what it was asked."""

from collections.abc import Sequence
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.events import Outcome
from ..gateway.record import Entry
from ..memory.history import Past
from .column import Column
from .look import AMBER, DIM, GREEN
from .parts import sign, small_button, words
from .requests import Requests, day_heading

_MARKS = {
    Outcome.DONE: ("✓", GREEN, ""),
    Outcome.FAILED: ("✗", AMBER, "できませんでした"),
    Outcome.STOPPED: ("–", DIM, "途中で止めました"),
}
_NOTHING = "まだ何もしていません。JARVIS が操作したことは、すべてここに残ります。"
_VIEWS = (
    ("したこと", "JARVIS が操作したこと。元に戻せるものもあります"),
    ("頼んだこと", "AI に考えてもらったことや、調べてもらったことと、その答え"),
)
_SURE = (
    "操作の記録を、毎日の控えからも全部消しますか？ 操作を元に戻すことも、できなくなります。",
    "頼んだことの記録を、答えも含めて、毎日の控えからも全部消しますか？",
)


class RecordPage(QWidget):
    # The number of what is to be taken back
    takes_back = Signal(int)
    cleared = Signal()
    # The same for what was asked
    dropped = Signal(int)
    requests_cleared = Signal()
    followed = Signal(str)
    # The other of both is looked at now.
    turned = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._group = QButtonGroup(self)
        head = QHBoxLayout()
        head.setSpacing(0)
        for number, (name, tip) in enumerate(_VIEWS):
            button = QPushButton(name)
            button.setCheckable(True)
            button.setProperty("kind", "part")
            button.setMinimumWidth(96)
            button.setToolTip(tip)
            self._group.addButton(button, number)
            head.addWidget(button)
        self._group.button(0).setChecked(True)
        self._group.idClicked.connect(self._go_to)
        self._clear = small_button("記録を消す…")
        self._clear.clicked.connect(self._ask)
        head.addStretch()
        head.addWidget(self._clear)
        self._list = Column(0, 0, 10, 8, spacing=0)
        self._shown: Sequence[tuple[Entry, bool]] = ()
        self._list.put(words(_NOTHING, dim=True))
        self._requests = Requests()
        self._requests.dropped.connect(self.dropped)
        self._requests.followed.connect(self.followed)
        self._any: Sequence[Past] = ()
        self._views = QStackedWidget()
        for view in (self._list, self._requests):
            self._views.addWidget(view)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 8, 0, 0)
        column.setSpacing(8)
        column.addLayout(head)
        column.addWidget(self._views, 1)
        self._clear.hide()

    @property
    def looks_at_requests(self) -> bool:
        return self._views.currentIndex() == 1

    def _go_to(self, view: int) -> None:
        self._views.setCurrentIndex(view)
        self._offer_to_clear()
        self.turned.emit()

    def _offer_to_clear(self) -> None:
        self._clear.setVisible(bool(self._any if self.looks_at_requests else self._shown))

    def show_requests(self, past: Sequence[Past]) -> None:
        self._any = past
        self._requests.show_requests(past)
        self._offer_to_clear()

    def show_entries(self, entries: Sequence[tuple[Entry, bool]]) -> None:
        if entries == self._shown:
            return
        self._shown = entries
        self._offer_to_clear()
        at = self._list.verticalScrollBar().value()
        self._list.clear()
        if not entries:
            self._list.put(words(_NOTHING, dim=True))
        day = None
        for entry, can_undo in entries:
            when = datetime.fromtimestamp(entry.at)
            if when.date() != day:
                day = when.date()
                self._list.put(day_heading(when))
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
        what = words(entry.what)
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
        texts = QVBoxLayout()
        texts.setSpacing(0)
        texts.addWidget(what)
        texts.addWidget(words(why, dim=True))
        for part in (at, sign(mark, colour)):
            row.addWidget(part, 0, Qt.AlignmentFlag.AlignTop)
        row.addLayout(texts, 1)
        if can_undo:
            undo = small_button("元に戻す", f"{entry.what}を元に戻す")
            undo.clicked.connect(lambda: self.takes_back.emit(entry.id))
            row.addWidget(undo, 0, Qt.AlignmentFlag.AlignVCenter)
        return line

    def _ask(self) -> None:
        box = QMessageBox(self)
        box.setText(_SURE[self._views.currentIndex()])
        yes = box.addButton("消す", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("やめる", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is yes:
            (self.requests_cleared if self.looks_at_requests else self.cleared).emit()
