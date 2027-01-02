"""The conversation in the window."""

import html
import math
from collections.abc import Sequence

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeyEvent,
    QResizeEvent,
    QTextOption,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
)

from ..core.events import (
    Aside,
    Asking,
    Event,
    JarvisSaid,
    LookedUp,
    Opinion,
    PartLookedUp,
    Problem,
    Source,
    UserSaid,
)
from ..core.text import gap
from . import markup
from .column import Column
from .look import CODE_FAMILIES

# Older ones make room, so that JARVIS can run for weeks.
_MOST = 200
_MOST_PAGES = 3
_WIDEST = 760


class Words(QTextBrowser):
    """Text that is as wide and as high as it has to be. It can be selected, and its links can be followed."""

    def __init__(self) -> None:
        super().__init__()
        self.setProperty("kind", "words")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setOpenLinks(False)
        self.document().setDocumentMargin(0)

    def fit(self, widest: int) -> None:
        document = self.document()
        document.setTextWidth(-1)
        width = min(widest, math.ceil(document.idealWidth()) + 1)
        document.setTextWidth(width)
        self.setFixedSize(width, math.ceil(document.size().height()))

    def loadResource(self, kind: int, name: object) -> None:
        """Nothing that somebody has written may make this program open a file or an address."""

    def wheelEvent(self, event: QWheelEvent) -> None:
        # It is the conversation that moves.
        event.ignore()


class Code(QFrame):
    """A program, with a button that copies it."""

    def __init__(self) -> None:
        super().__init__()
        self.setProperty("kind", "code")
        self._copy = QPushButton("コピー")
        self._copy.setProperty("kind", "small")
        self._copy.clicked.connect(self._take)
        title = QLabel("プログラム")
        title.setProperty("kind", "dim")
        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch()
        head.addWidget(self._copy)
        self._text = _Lines()
        column = QVBoxLayout(self)
        column.setContentsMargins(10, 6, 6, 6)
        column.setSpacing(4)
        column.addLayout(head)
        column.addWidget(self._text)

    def add(self, line: str) -> None:
        self._text.appendPlainText(line)
        self._text.horizontalScrollBar().setValue(0)

    def fit(self, widest: int) -> None:
        self.setFixedWidth(widest)
        self._text.fit()

    def _take(self) -> None:
        QGuiApplication.clipboard().setText(self._text.toPlainText())
        self._copy.setText("コピーしました")
        QTimer.singleShot(1500, self._copy, lambda: self._copy.setText("コピー"))


class _Lines(QPlainTextEdit):
    def __init__(self) -> None:
        super().__init__()
        self.setProperty("kind", "words")
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        font = QFont()
        font.setFamilies(CODE_FAMILIES)
        font.setFixedPitch(True)
        self.setFont(font)

    def fit(self) -> None:
        lines = self.blockCount() * QFontMetrics(self.font()).lineSpacing()
        self.setFixedHeight(lines + 2 * round(self.document().documentMargin()) + 14)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.angleDelta().x() or event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            super().wheelEvent(event)
        else:
            event.ignore()


class Bubble(QFrame):
    """One thing that was said. It can grow while JARVIS is still at it."""

    followed = Signal(str)

    def __init__(self, kind: str, name: str = "") -> None:
        super().__init__()
        self.setProperty("kind", kind)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._column = QVBoxLayout(self)
        self._column.setSpacing(6)
        bare = kind == "aside"
        self._column.setContentsMargins(*((4, 0, 4, 0) if bare else (13, 8, 13, 10)))
        self._column.setSizeConstraint(QVBoxLayout.SizeConstraint.SetFixedSize)
        if name:
            title = QLabel(name)
            title.setProperty("kind", "name")
            self._column.addWidget(title)
        self._parts: list[Words | Code] = []
        self._written = ""
        self._widest = _WIDEST

    def say(self, text: str, *, code: bool = False, new_line: bool = True) -> None:
        """Adds a sentence, or a line of a program."""
        last = self._parts[-1] if self._parts else None
        if code:
            part = last if isinstance(last, Code) else self._add(Code())
            part.add(text)
            part.fit(self._inner_width)
            self._column.activate()
            return
        if not isinstance(last, Words):
            self._written = ""
        self._written += gap(self._written, text, new_line=new_line) + text
        words = last if isinstance(last, Words) else self._add(Words())
        words.setHtml(markup.rich(self._written))
        words.fit(self._inner_width)
        self._column.activate()

    def show_html(self, text: str) -> None:
        words = self._add(Words())
        words.setHtml(text)
        words.fit(self._inner_width)
        self._column.activate()

    def show_pages(self, pages: Sequence[tuple[str, str]]) -> None:
        """Where it is from, each as title and address."""
        if pages:
            links = "　".join(markup.link(url, title or url) for title, url in pages[:_MOST_PAGES])
            self.show_html(markup.small(f"出典: {links}"))

    def fit(self, widest: int) -> None:
        self._widest = widest
        for part in self._parts:
            part.fit(self._inner_width)
        self._column.activate()

    @property
    def _inner_width(self) -> int:
        margins = self._column.contentsMargins()
        return self._widest - margins.left() - margins.right()

    def _add[T: Words | Code](self, part: T) -> T:
        self._parts.append(part)
        self._column.addWidget(part)
        part.show()
        if isinstance(part, Words):
            part.anchorClicked.connect(lambda url: self.followed.emit(url.toString()))
        return part


class Conversation(Column):
    """Everything that was said, the newest at the bottom."""

    # A link was clicked.
    followed = Signal(str)

    def __init__(self) -> None:
        super().__init__(6, 6, 6, 10, spacing=10)
        self._bubbles: list[Bubble] = []
        # The replies that may still go on, and the last thing that was said to each turn.
        self._replies: dict[tuple[int, Source, str], Bubble] = {}
        self._answers: dict[int, Bubble] = {}
        self._at_end = True
        bar = self.verticalScrollBar()
        bar.valueChanged.connect(self._moved)
        bar.rangeChanged.connect(self._grown)

    def show_event(self, event: Event) -> None:
        match event:
            case UserSaid(text=text):
                self._at_end = True
                self._add(Bubble("user")).show_html(markup.plain(text))
            case JarvisSaid(turn=turn, source=source, by=by):
                bubble = None if event.first else self._replies.get((turn, source, by))
                if not bubble:
                    bubble = self._add(Bubble("jarvis", f"JARVIS（{by}）" if by else "JARVIS"))
                    self._replies[turn, source, by] = self._answers[turn] = bubble
                bubble.say(event.text, code=event.code, new_line=event.new_line)
            case Asking():
                self._aside(event.shown)
            case Opinion(text=text):
                self._add(Bubble("opinion", event.title)).say(text)
            case PartLookedUp(question=question, pages=pages):
                bubble = self._add(Bubble("opinion", question))
                bubble.say(event.shown)
                bubble.show_pages(pages)
            case LookedUp(turn=turn, pages=pages):
                (self._answers.get(turn) or self._add(Bubble("aside"))).show_pages(pages)
            case Aside(text=text):
                self._aside(text)
            case Problem(text=text):
                self._add(Bubble("problem")).show_html(markup.advice(text))
            case _:
                return
        self.settle()

    def note(self, text: str) -> None:
        self.note_html(markup.advice(text))

    def note_html(self, text: str) -> None:
        self._add(Bubble("note")).show_html(text)
        self.settle()

    def go_to_end(self) -> None:
        self._at_end = True
        self._grown()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        for bubble in self._bubbles:
            bubble.fit(self._widest)
        self.settle()

    @property
    def _widest(self) -> int:
        return max(200, min(_WIDEST, round(0.9 * (self.viewport().width() - 12))))

    def _aside(self, text: str) -> None:
        self._add(Bubble("aside")).show_html(markup.small(html.escape(text)))

    def _add(self, bubble: Bubble) -> Bubble:
        bubble.fit(self._widest)
        bubble.followed.connect(self.followed)
        side = (
            Qt.AlignmentFlag.AlignRight if bubble.property("kind") == "user" else Qt.AlignmentFlag.AlignLeft
        )
        self.put(bubble, side)
        self._bubbles.append(bubble)
        if len(self._bubbles) > _MOST:
            self._forget(self._bubbles.pop(0))
        return bubble

    def _forget(self, bubble: Bubble) -> None:
        for known in (self._replies, self._answers):
            for key in [key for key, value in known.items() if value is bubble]:
                del known[key]  # type: ignore[arg-type]
        self._column.removeWidget(bubble)
        bubble.deleteLater()

    def _moved(self, value: int) -> None:
        self._at_end = value >= self.verticalScrollBar().maximum() - 20

    def _grown(self) -> None:
        if self._at_end:
            bar = self.verticalScrollBar()
            bar.setValue(bar.maximum())


class Entry(QPlainTextEdit):
    """Where the user types. Enter sends it, and Shift+Enter begins a new line."""

    sent = Signal(str)
    _MOST_LINES = 7

    def __init__(self) -> None:
        super().__init__()
        self.setPlaceholderText("メッセージを入力（Enter で送信、Shift+Enter で改行）")
        self.setAccessibleName("メッセージ")
        self.setTabChangesFocus(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._last = ""
        self.textChanged.connect(self._fit)
        self._fit()

    def send(self) -> None:
        if text := self.toPlainText().strip():
            self._last = text
            self.clear()
            self.sent.emit(text)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        plain = not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and plain:
            self.send()
        elif event.key() == Qt.Key.Key_Up and plain and not self.toPlainText():
            self.setPlainText(self._last)
            self.moveCursor(self.textCursor().MoveOperation.End)
        else:
            super().keyPressEvent(event)

    def sizeHint(self) -> QSize:
        return QSize(200, self.height())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        # This kind of document counts its height in lines.
        lines = max(1, round(self.document().size().height()))
        high = min(lines, self._MOST_LINES) * QFontMetrics(self.font()).lineSpacing()
        self.setFixedHeight(high + 2 * round(self.document().documentMargin()) + 14)
        policy = Qt.ScrollBarPolicy
        self.setVerticalScrollBarPolicy(
            policy.ScrollBarAsNeeded if lines > self._MOST_LINES else policy.ScrollBarAlwaysOff
        )
