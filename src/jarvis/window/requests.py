"""What the experts were asked, and what came of it: to be read once more, and to be crossed out."""

from collections.abc import Iterator, Sequence
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from ..core.events import Outcome
from ..core.router import Job
from ..core.text import fold
from ..memory.history import Past
from ..routines.times import length
from .chat import Bubble
from .column import Column
from .look import AMBER, DIM, GREEN
from .parts import heading, sign, small_button, words

_MARKS = {
    Outcome.DONE: ("✓", GREEN, ""),
    Outcome.FAILED: ("✗", AMBER, "答えられませんでした"),
    Outcome.STOPPED: ("–", DIM, "途中で止めました"),
}
_EMPTY = (
    "まだ何も頼まれていません。AI に考えてもらったことや、調べてもらったことは、答えと一緒にここに残ります。"
)
_NOTHING_FITS = "当てはまるものはありません。"
_FENCE = "```"


class Requests(QWidget):
    dropped = Signal(int)
    # A link in an answer was clicked.
    followed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._past: Sequence[Past] = ()
        # The numbers of those whose answers are to be seen
        self._open: set[int] = set()
        self._search = QLineEdit()
        self._search.setPlaceholderText("頼んだことと、その答えの中から探す")
        self._search.setAccessibleName("頼んだことと、その答えの中から探す")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._show)
        self._list = Column(0, 0, 10, 8, spacing=0)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        column.addWidget(self._search)
        column.addWidget(self._list, 1)
        self._show()

    def show_requests(self, past: Sequence[Past]) -> None:
        if past != self._past:
            self._past = past
            self._show()

    def _show(self) -> None:
        wanted = fold(self._search.text())
        fitting = [one for one in self._past if wanted in fold(f"{one.asked} {one.answer}")]
        self._search.setVisible(bool(self._past))
        at = self._list.verticalScrollBar().value()
        self._list.clear()
        if not fitting:
            self._list.put(words(_NOTHING_FITS if self._past else _EMPTY, dim=True))
        day = None
        for one in fitting:
            when = datetime.fromtimestamp(one.began)
            if when.date() != day:
                day = when.date()
                self._list.put(day_heading(when))
            request = Request(one, when, one.id in self._open)
            request.turned.connect(self._turned)
            request.dropped.connect(self.dropped)
            request.followed.connect(self.followed)
            self._list.put(request)
        self._list.settle()
        self._list.verticalScrollBar().setValue(at)

    def _turned(self, number: int, now: bool) -> None:
        (self._open.add if now else self._open.discard)(number)


class Request(QFrame):
    """One of them. The answer is only made when somebody wants to see it."""

    turned = Signal(int, bool)
    dropped = Signal(int)
    followed = Signal(str)

    def __init__(self, past: Past, when: datetime, open: bool) -> None:
        super().__init__()
        self._past = past
        self._answer: Bubble | None = None
        mark, colour, how = _MARKS[past.outcome]
        at = QLabel(f"{when:%H:%M}")
        at.setProperty("kind", "dim")
        about = [
            how,
            past.who,
            "調べもの" if past.job == Job.SEARCH else "",
            length(past.took) if past.outcome is Outcome.DONE else "",
        ]
        texts = QVBoxLayout()
        texts.setSpacing(0)
        texts.addWidget(words(past.asked))
        texts.addWidget(words("・".join(part for part in about if part), dim=True))
        self._turn = small_button("")
        if not past.answer and not past.pages:
            self._turn.hide()
        self._turn.clicked.connect(lambda: self._unfold(self._answer is None or self._answer.isHidden()))
        away = small_button("消す", f"「{past.asked}」の記録を消す")
        away.clicked.connect(lambda: self.dropped.emit(past.id))
        row = QHBoxLayout()
        row.setSpacing(10)
        for part in (at, sign(mark, colour)):
            row.addWidget(part, 0, Qt.AlignmentFlag.AlignTop)
        row.addLayout(texts, 1)
        for button in (self._turn, away):
            row.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(0, 5, 0, 5)
        self._column.setSpacing(6)
        self._column.addLayout(row)
        self._name()
        if open:
            self._unfold(True)

    def _unfold(self, now: bool) -> None:
        if now and self._answer is None:
            self._answer = Bubble("opinion")
            self._answer.followed.connect(self.followed)
            for text, code in pieces(self._past.answer):
                self._answer.say(text, code=code)
            self._answer.show_pages(self._past.pages)
            self._column.addWidget(self._answer)
            self._fit()
        if self._answer:
            self._answer.setVisible(now)
        self._name()
        self.turned.emit(self._past.id, now)

    def _name(self) -> None:
        there = self._answer is not None and not self._answer.isHidden()
        self._turn.setText("閉じる" if there else "答え")
        self._turn.setAccessibleName(f"「{self._past.asked}」の答えを{'閉じる' if there else '見る'}")

    def _fit(self) -> None:
        if self._answer and self.width() > 0:
            self._answer.fit(max(200, self.width() - 2))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()


def day_heading(when: datetime) -> QLabel:
    title = heading(f"{when.month}月{when.day}日（{'月火水木金土日'[when.weekday()]}）")
    title.setContentsMargins(0, 8, 0, 4)
    return title


def pieces(answer: str) -> Iterator[tuple[str, bool]]:
    """The answer in pieces, each with whether it is a program."""
    kept: list[str] = []
    code = False
    for line in answer.split("\n"):
        if not line.strip().startswith(_FENCE):
            kept.append(line)
            continue
        if kept:
            yield "\n".join(kept), code
        kept, code = [], not code
    if text := "\n".join(kept):
        yield text, code
