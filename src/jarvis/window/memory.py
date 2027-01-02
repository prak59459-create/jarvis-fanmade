"""What JARVIS keeps in mind about the user, in the window: to look through, to correct, and to cross out."""

from datetime import datetime

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..app import Kept
from ..core.text import fold
from ..memory.notes import LONGEST, Kind, Note, Source
from .column import Column
from .look import AMBER
from .parts import empty, heading, small_button, words

# What it has picked up by itself, and how many documents it has read, changes while somebody looks.
_EVERY = 2000
_TITLES = {Kind.HOW: "話し方・呼び方", Kind.FACT: "覚えていること"}
_SOURCES = {Source.SAID: "言われて覚えた", Source.LEARNED: "会話から覚えた", Source.TYPED: "ここで書いた"}
_EMPTY = "まだ何も覚えていません。「妹の誕生日は5月3日、覚えておいて」のように言うか、「書き足す」で書いてください。"
_NOTHING_FITS = "当てはまるものはありません。"
_NO_DOCUMENTS = "選んだフォルダの書類（PDF・Word・メモなど）を、答えるときに調べられるようになります。"


class MemoryPage(QWidget):
    wants_state = Signal()
    # The user wants to write something down, or to correct the note with this number.
    wants_to_write = Signal(object)
    dropped = Signal(int)
    cleared = Signal()
    wants_settings = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._kept: Kept | None = None
        self._search = QLineEdit()
        self._search.setPlaceholderText("覚えていることの中から探す")
        self._search.setAccessibleName("覚えていることの中から探す")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._show)
        self._add = QPushButton("書き足す…")
        self._add.setProperty("kind", "main")
        self._add.clicked.connect(lambda: self.wants_to_write.emit(None))
        head = QHBoxLayout()
        head.addWidget(self._search, 1)
        head.addWidget(self._add)

        self._notes = QWidget()
        self._rows = QVBoxLayout(self._notes)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(0)
        self._documents = words(dim=True)
        choose = small_button("使う書類のフォルダを選ぶ…")
        choose.clicked.connect(self.wants_settings)
        self._clear = small_button("全部忘れる…")
        self._clear.clicked.connect(self._ask)
        buttons = QHBoxLayout()
        buttons.addWidget(choose)
        buttons.addStretch()
        buttons.addWidget(self._clear)
        below = QWidget()
        column = QVBoxLayout(below)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addWidget(heading("書類"))
        column.addWidget(self._documents)
        column.addLayout(buttons)

        self._list = Column(0, 0, 10, 8, spacing=18)
        self._list.put(self._notes)
        self._list.put(below)
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 8, 0, 0)
        whole.setSpacing(8)
        whole.addLayout(head)
        whole.addWidget(self._list, 1)
        self._timer = QTimer(self, interval=_EVERY)
        self._timer.timeout.connect(self.wants_state)
        self.show_kept(None)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._timer.start()
        self.wants_state.emit()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._timer.stop()

    def show_kept(self, kept: Kept | None) -> None:
        """None while JARVIS is not there to tell."""
        for part in (self._search, self._add):
            part.setEnabled(kept is not None)
        self._list.setVisible(kept is not None)
        if kept == self._kept or kept is None:
            self._kept = kept
            return
        notes = self._kept.notes if self._kept else None
        self._kept = kept
        self._documents.setText(_about_documents(kept.documents, kept.unread))
        self._clear.setVisible(bool(kept.notes))
        if kept.notes != notes:
            self._show()

    def _show(self) -> None:
        if self._kept is None:
            return
        wanted = fold(self._search.text())
        fitting = [note for note in self._kept.notes if wanted in fold(note.text)]
        at = self._list.verticalScrollBar().value()
        empty(self._rows)
        if not fitting:
            self._put(words(_NOTHING_FITS if self._kept.notes else _EMPTY, dim=True))
        for kind, title in _TITLES.items():
            # What was told last is what one may want to correct.
            those = sorted((note for note in fitting if note.kind is kind), key=lambda note: -note.at)
            if those:
                name = heading(title)
                name.setContentsMargins(0, 8, 0, 4)
                self._put(name)
            for note in those:
                self._put(self._line(note))
        self._list.settle()
        self._list.verticalScrollBar().setValue(at)

    def _put(self, part: QWidget) -> None:
        self._rows.addWidget(part)
        part.show()

    def _line(self, note: Note) -> QWidget:
        line = QFrame()
        about = [f"{datetime.fromtimestamp(note.at):%Y/%m/%d}", _SOURCES[note.source]]
        if note.shared:
            about.append("クラウドの AI にも伝える")
        texts = QVBoxLayout()
        texts.setSpacing(0)
        texts.addWidget(words(note.text))
        texts.addWidget(words("・".join(about), dim=True))
        change = small_button("直す", f"「{note.text}」を直す")
        change.clicked.connect(lambda: self.wants_to_write.emit(note))
        away = small_button("忘れる", f"「{note.text}」を忘れる")
        away.clicked.connect(lambda: self.dropped.emit(note.id))
        row = QHBoxLayout(line)
        row.setContentsMargins(0, 5, 0, 5)
        row.setSpacing(8)
        row.addLayout(texts, 1)
        for button in (change, away):
            row.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        return line

    def _ask(self) -> None:
        box = QMessageBox(self)
        box.setText(
            "覚えていることと、これまでの会話や調べものの記録を、全部消しますか？ "
            "毎日の控えからも消すので、元には戻せません。\n\n"
            "予約と、操作の記録は残ります。"
        )
        yes = box.addButton("全部忘れる", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("やめる", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is yes:
            self.cleared.emit()


class Writing(QDialog):
    """A note is written, or corrected."""

    # The text, what kind of note it is, and whether the AI services on the internet may know it
    wanted = Signal(str, object, bool)

    def __init__(self, note: Note | None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("覚えていることを直す" if note else "覚えることを書く")
        self.setMinimumWidth(440)
        self._text = QPlainTextEdit(note.text if note else "")
        self._text.setPlaceholderText("例: 妹の誕生日は5月3日")
        self._text.setAccessibleName("覚えること")
        self._text.setTabChangesFocus(True)
        self._text.setFixedHeight(4 * self._text.fontMetrics().lineSpacing() + 18)
        self._kind = QComboBox()
        for kind, name in (
            (Kind.FACT, "覚えておいてほしいこと"),
            (Kind.HOW, "話し方や呼び方の希望（いつも守る）"),
        ):
            self._kind.addItem(name, kind)
        self._kind.setAccessibleName("種類")
        self._kind.setCurrentIndex(self._kind.findData(note.kind if note else Kind.FACT))
        self._shared = QCheckBox("クラウドの AI にも伝えてよい")
        self._shared.setChecked(bool(note and note.shared))
        self._why = words()
        self._why.setStyleSheet(f"color: {AMBER}")
        self._why.hide()
        buttons = QDialogButtonBox()
        self._keep = buttons.addButton("直す" if note else "覚える", QDialogButtonBox.ButtonRole.AcceptRole)
        self._keep.setProperty("kind", "main")
        buttons.addButton("やめる", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._want)
        buttons.rejected.connect(self.reject)
        column = QVBoxLayout(self)
        column.setContentsMargins(18, 16, 18, 14)
        column.setSpacing(10)
        column.addWidget(self._text)
        column.addWidget(self._kind)
        column.addWidget(self._shared)
        column.addWidget(words("外しておくと、このパソコンの中の AI だけが使います。", dim=True))
        column.addWidget(self._why)
        column.addWidget(buttons)

    def refuse(self, why: str) -> None:
        """It is not kept as it stands here."""
        self._keep.setEnabled(True)
        self._why.setText(why)
        self._why.show()
        # It takes some room, which is not to be taken from the text.
        self.adjustSize()

    def _want(self) -> None:
        text = self._text.toPlainText().strip()
        if len(text) > LONGEST:
            self.refuse(f"{LONGEST}文字までにしてください（今は{len(text)}文字）。")
        elif text:
            self._keep.setEnabled(False)
            # Qt has made a plain text of it.
            self.wanted.emit(text, Kind(self._kind.currentData()), self._shared.isChecked())


def _about_documents(count: int, unread: int) -> str:
    if not count and not unread:
        return _NO_DOCUMENTS
    reads = f"残りの{unread}件を読んでいます。" if unread else ""
    return f"{count}件の書類の中を調べられます。{reads}"
