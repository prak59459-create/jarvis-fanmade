"""What the setup, the check and the hearing test have to say, as it comes in."""

import html
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QScrollArea, QVBoxLayout, QWidget

from ..tell import Finding, OnProgress
from . import markup
from .look import AMBER, CYAN, DIM, GREEN, RED
from .worker import Worker

_SHOW_EVERY = 0.1
# On the page of the setup, the setup is a button.
_BUTTON = "「準備を始める」"


class Report(QScrollArea):
    """Grows downwards; the newest line is always in sight."""

    followed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._begin()
        bar = self.verticalScrollBar()
        bar.rangeChanged.connect(lambda low, high: bar.setValue(high))

    def clear(self) -> None:
        self._begin()

    def say(self, text: str) -> None:
        if text := text.strip():
            self._line(markup.advice(text, _BUTTON))

    def ask(self, text: str) -> None:
        label = self._line(f'<p style="margin: 6px 0">{html.escape(text)}</p>')
        label.setProperty("kind", "ask")

    def step(self, number: int, of: int, what: str) -> None:
        self._line(
            f'<p style="margin: 10px 0 2px 0"><span style="color: {CYAN}">{number}/{of}</span>'
            f"&nbsp; <b>{html.escape(what)}</b></p>"
        )

    def show_findings(self, findings: Iterable[Finding]) -> None:
        for f in findings:
            mark, colour = ("✓", GREEN) if f.ok else ("✗", RED) if f.needed else ("–", DIM)
            text = (
                f'<table cellspacing="0" cellpadding="2"><tr><td width="20" style="color: {colour}"><b>{mark}</b>'
                f"</td><td><b>{html.escape(f.what)}</b>&nbsp; {html.escape(f.detail)}</td></tr>"
            )
            if f.advice and not f.ok:
                text += (
                    f'<tr><td></td><td style="color: {AMBER}">{markup.advice(f.advice, _BUTTON)}</td></tr>'
                )
            self._line(text + "</table>")

    def bar(self, what: str, unit: str) -> "Bar":
        bar = Bar(what, unit)
        self._add(bar)
        return bar

    def _begin(self) -> None:
        inner = QWidget()
        self._column = QVBoxLayout(inner)
        self._column.setContentsMargins(4, 0, 12, 8)
        self._column.setSpacing(4)
        self._column.addStretch(1)
        self.setWidget(inner)

    def _line(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
        label.linkActivated.connect(self.followed)
        self._add(label)
        return label

    def _add(self, line: QWidget) -> None:
        self._column.insertWidget(self._column.count() - 1, line)


class Bar(QFrame):
    """How far something has come."""

    def __init__(self, what: str, unit: str) -> None:
        super().__init__()
        self._unit = unit
        name = QLabel(what)
        name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._count = QLabel("待っています…")
        self._count.setProperty("kind", "dim")
        self._bar = QProgressBar()
        self._bar.setTextVisible(False)
        self._bar.setRange(0, 1000)
        words = QHBoxLayout()
        words.addWidget(name, 1)
        words.addWidget(self._count)
        column = QVBoxLayout(self)
        column.setContentsMargins(24, 2, 4, 6)
        column.setSpacing(5)
        column.addLayout(words)
        column.addWidget(self._bar)

    def go_on(self, done: int, size: int) -> None:
        self._bar.setValue(round(1000 * done / size) if size else 0)
        if self._unit == "MB":
            done, size = round(done / 1e6), round(size / 1e6)
        self._count.setText(f"{done}%" if self._unit == "%" else f"{done:,} / {size:,} {self._unit}")

    def end(self, well: bool) -> None:
        if well:
            self._bar.setValue(1000)
        self._count.setText("完了" if well else "失敗")


class Telling:
    """The report, for those who work in the other thread. See `jarvis.tell.Teller`."""

    def __init__(self, worker: Worker, report: Report) -> None:
        self._worker, self._report = worker, report

    def say(self, text: str) -> None:
        self._worker.tell(lambda: self._report.say(text))

    def ask(self, text: str) -> None:
        self._worker.tell(lambda: self._report.ask(text))

    def step(self, number: int, of: int, what: str) -> None:
        self._worker.tell(lambda: self._report.step(number, of, what))

    def show(self, findings: Iterable[Finding]) -> None:
        found = list(findings)
        self._worker.tell(lambda: self._report.show_findings(found))

    @contextmanager
    def progress(self, what: str, unit: str = "MB") -> Iterator[OnProgress]:
        made: list[Bar] = []
        self._worker.tell(lambda: made.append(self._report.bar(what, unit)))
        shown = 0.0

        def go_on(done: int, size: int) -> None:
            nonlocal shown
            # A download reports every piece, which is far more often than anybody can read.
            if (now := time.monotonic()) - shown > _SHOW_EVERY:
                shown = now
                self._worker.tell(lambda: made[0].go_on(done, size))

        well = False
        try:
            yield go_on
            well = True
        finally:
            self._worker.tell(lambda: made[0].end(well))
