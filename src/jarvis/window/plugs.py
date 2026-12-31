"""Programs of others with tools for JARVIS: they are added here, and the user says what they may do."""

import re
from collections.abc import Callable, Mapping
from dataclasses import replace
from functools import partial
from typing import Any

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import keys
from ..core.hands import Leave
from ..gateway.permissions import WORDS
from ..plugs import book, line
from ..plugs.book import BookError, Plug
from ..plugs.line import Line, Status
from . import markup
from .look import AMBER, DIM, GREEN, TEXT
from .parts import Choice, page, words
from .worker import Job, Worker

GUIDE = "https://github.com/prak59459-create/jarvis-fanmade#道具を足す"

_ABOUT = (
    "ほかのサービスやプログラムの道具を、JARVIS に使わせます。"
    f"「MCP」に対応しているものなら、何でも足せます（{markup.link(GUIDE, '例と、詳しい説明')}）。"
)
_HOW = "説明書にあるアドレス（https://…）、コマンド（npx … や uvx …）、設定（JSON）のどれかを、そのまま貼り付けてください。"
_BEWARE_THERE = (
    "ここには、JARVIS が渡した言葉が送られます。信頼できるサービスか、確かめてから足してください。"
)
_BEWARE_HERE = "このプログラムは、このパソコンで、あなたと同じことができます。信頼できる人が作ったものか、確かめてから足してください。"
_LATER = "貼り付けてください（後からでも入れられます）"
_NOT_THERE = "ここに貼り付けてください"
_IS_THERE = "入力済み（変えるときだけ、貼り付けてください）"
_STATES = {
    Status.CONNECTING: ("つないでいます…", DIM),
    Status.READY: ("つながっています", GREEN),
    Status.SIGN_IN: ("サインインが必要です", AMBER),
    Status.KEY: ("キーが必要です", AMBER),
    Status.BROKEN: ("つながりません", AMBER),
}
_OFF = ("使わない設定です", DIM)
_ASLEEP = ("JARVIS が動いていません", DIM)
# How often it looks whether something has changed over there
_LOOKS_EVERY = 400


class Plugging(QDialog):
    """The window does what is wanted here."""

    # mcp.json is different now. With a name: this one is to begin anew, whether it has changed or not.
    changed = Signal(str)

    def __init__(
        self, worker: Worker, lines: Callable[[], Mapping[str, Line] | None], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("道具を足す")
        self.setMinimumSize(780, 580)
        self._worker = worker
        self._lines = lines
        self._jobs: list[Job] = []
        self._signing_in: Job | None = None
        self._gone = False
        self._plugs: dict[str, Plug] = {}
        self._new: list[New] = []

        self._said = words(dim=True)
        self._pages = QStackedWidget()
        for content in (self._list_page(), self._add_page()):
            self._pages.addWidget(content)
        close = QPushButton("閉じる")
        close.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(self._said, 1)
        row.addWidget(close, 0, Qt.AlignmentFlag.AlignBottom)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 16)
        column.setSpacing(12)
        column.addWidget(self._pages, 1)
        column.addLayout(row)
        self._read()
        # If the file makes no sense, that is what the user has to know first.
        if not self._plugs and not self._said.text():
            self._go_and_add()
        timer = QTimer(self)
        timer.timeout.connect(self._look)
        timer.start(_LOOKS_EVERY)

    def done(self, how: int) -> None:
        self._gone = True
        for job in self._jobs:
            job.stop()
        super().done(how)

    # The page with those that are there

    def _list_page(self) -> QWidget:
        content, column = page("足した道具")
        self._list = QTreeWidget()
        self._list.setHeaderHidden(True)
        self._list.setRootIsDecorated(False)
        self._list.setFixedWidth(230)
        self._list.setAccessibleName("足した道具")
        self._list.currentItemChanged.connect(lambda item: self._show(item.text(0) if item else ""))
        self._list.itemChanged.connect(self._ticked)
        add = QPushButton("足す…")
        add.setProperty("kind", "main")
        add.clicked.connect(self._go_and_add)
        left = QVBoxLayout()
        left.addWidget(self._list, 1)
        left.addWidget(add)
        self._details = Details()
        self._details.decided.connect(self._write)
        # Not at once: the fields for the keys are made anew, and the one that was typed into is still at it.
        self._details.given.connect(self._keep_keys, Qt.ConnectionType.QueuedConnection)
        self._details.wants_sign_in.connect(self._sign_in)
        self._details.wants_again.connect(lambda: self.changed.emit(self._details.plug.name))
        self._details.wants_out.connect(self._remove)
        row = QHBoxLayout()
        row.setSpacing(18)
        row.addLayout(left)
        row.addWidget(self._details, 1)
        column.addLayout(row, 1)
        return content

    def _read(self, choose: str = "") -> None:
        """Shows what stands in mcp.json."""
        try:
            self._plugs = book.read()
        except BookError as error:
            self._plugs = {}
            self._said.setText(str(error))
        choose = choose or self._details.plug.name
        self._list.blockSignals(True)
        self._list.clear()
        for name, plug in self._plugs.items():
            item = QTreeWidgetItem(self._list, [name])
            item.setFlags(
                Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable
            )
            item.setCheckState(0, Qt.CheckState.Checked if plug.on else Qt.CheckState.Unchecked)
            if name == choose or not self._list.currentItem():
                self._list.setCurrentItem(item)
        self._list.blockSignals(False)
        chosen = self._list.currentItem()
        self._show(chosen.text(0) if chosen else "")
        self._look()

    def _show(self, name: str) -> None:
        self._details.setVisible(name in self._plugs)
        if name in self._plugs:
            self._details.show_plug(self._plugs[name])
            self._look()

    def _look(self) -> None:
        """How they are just now."""
        lines = self._lines()
        for at in range(self._list.topLevelItemCount()):
            item = self._list.topLevelItem(at)
            if item and (plug := self._plugs.get(item.text(0))):
                state, colour = _state(plug, lines)
                item.setToolTip(0, state)
                if item.foreground(0).color() != QColor(colour):
                    # This is not the user who has ticked it.
                    self._list.blockSignals(True)
                    item.setForeground(0, QColor(TEXT if colour == GREEN else colour))
                    self._list.blockSignals(False)
        if (plug := self._details.plug).name in self._plugs:
            line = (lines or {}).get(plug.name) if plug.on else None
            self._details.show_line(line, *_state(plug, lines))

    def _ticked(self, item: QTreeWidgetItem, _: int) -> None:
        plug = self._plugs[item.text(0)]
        if (on := item.checkState(0) is Qt.CheckState.Checked) != plug.on:
            # The list is not done with it yet, and can't be filled anew.
            QTimer.singleShot(0, self, lambda: self._write(replace(plug, on=on)))

    def _write(self, plug: Plug) -> None:
        if self._tried(lambda: book.write(plug)):
            self.changed.emit("")
        self._read()

    def _keep_keys(self, found: Mapping[str, str]) -> None:
        plug = self._details.plug

        def keep() -> None:
            for place, key in found.items():
                keys.save(book.lock(plug.name, place), key)

        if self._tried(keep):
            self._details.show_plug(plug)
            self.changed.emit(plug.name)

    def _remove(self) -> None:
        plug = self._details.plug
        box = QMessageBox(self)
        box.setText(f"「{plug.name}」を消しますか。キーやサインインの記録も、一緒に消えます。")
        yes = box.addButton("消す", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("やめる", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not yes or not self._tried(lambda: book.remove(plug.name)):
            return
        # This goes on even if the user has closed everything.
        Job(self._worker, line.sign_out(plug), lambda job: None)
        self.changed.emit("")
        self._read()
        if not self._plugs:
            self._go_and_add()

    def _tried(self, change: Callable[[], None]) -> bool:
        try:
            change()
        except (BookError, keys.KeyStoreError, OSError) as error:
            self._said.setText(str(error))
            return False
        self._said.setText("")
        return True

    def _sign_in(self) -> None:
        if self._signing_in:
            self._signing_in.stop()
            return
        plug = self._details.plug
        self._said.setText("ブラウザでサインインしてください。終わったら、ここに戻ります…")
        self._details.is_signing_in(True)

        def open_page(address: str) -> None:
            self._worker.tell(lambda: QDesktopServices.openUrl(QUrl(address)))

        async def work() -> bool:
            await line.sign_in(plug, open_page)
            return True

        def over(job: Job) -> None:
            self._signing_in = None
            self._details.is_signing_in(False)
            self._said.setText("" if job.result else str(job.error or "やめました。"))
            if job.result:
                self.changed.emit(plug.name)

        self._signing_in = self._do(work(), over)

    # The page on which one is added

    def _add_page(self) -> QWidget:
        content, column = page("道具を足す")
        column.addWidget(words(_ABOUT, plain=False))
        column.addWidget(words(_HOW))
        self._pasted = QPlainTextEdit()
        self._pasted.setPlaceholderText(
            "例: https://mcp.example.com/mcp\n例: npx -y @example/some-mcp-server\n"
            '例: {"mcpServers": {"example": {"command": "uvx", "args": ["example-mcp"]}}}'
        )
        self._pasted.setAccessibleName("アドレス、コマンド、または JSON")
        self._pasted.setTabChangesFocus(True)
        self._pasted.setFixedHeight(116)
        self._pasted.textChanged.connect(self._understand)
        column.addWidget(self._pasted)
        self._hint = words(dim=True)
        column.addWidget(self._hint)
        self._found = QScrollArea()
        self._found.setWidgetResizable(True)
        column.addWidget(self._found, 1)
        self._take = QPushButton("足す")
        self._take.setProperty("kind", "main")
        self._take.clicked.connect(self._add)
        self._back = QPushButton("戻る")
        self._back.clicked.connect(lambda: self._pages.setCurrentIndex(0))
        row = QHBoxLayout()
        row.addWidget(self._take)
        row.addWidget(self._back)
        row.addStretch()
        column.addLayout(row)
        return content

    def _go_and_add(self) -> None:
        self._said.setText("")
        self._back.setVisible(bool(self._plugs))
        self._understand()
        self._pages.setCurrentIndex(1)
        self._pasted.setFocus()

    def _understand(self) -> None:
        """Shows what was pasted, before anything is done with it."""
        text = self._pasted.toPlainText()
        plugs: list[Plug] = []
        why = ""
        if text.strip():
            try:
                plugs = book.understand(text)
            except BookError as error:
                why = str(error)
        self._hint.setText(why)
        self._hint.setVisible(bool(why))
        inside, column = page()
        self._new = [New(plug) for plug in plugs]
        for new in self._new:
            column.addWidget(new)
        column.addStretch()
        self._found.setWidget(inside)
        self._take.setEnabled(bool(plugs))

    def _add(self) -> None:
        def add() -> None:
            taken = [new.taken() for new in self._new]
            if len({plug.name for plug, _ in taken}) < len(taken):
                raise BookError("同じ名前が二つあります。")
            for plug, found in taken:
                book.add(plug, found)
                added.append(plug.name)

        added: list[str] = []
        if self._tried(add):
            self._pasted.clear()
            self._pages.setCurrentIndex(0)
        if added:
            self._read(added[-1])
            self.changed.emit("")

    def _do(self, work: Any, then: Callable[[Job], None]) -> Job:
        job = Job(self._worker, work, lambda job: None if self._gone else then(job))
        self._jobs = [before for before in self._jobs if before.running] + [job]
        return job


class Details(QWidget):
    """One of them: how it is, what it is called, and what each of its tools may do."""

    # It is to be written down like this,
    decided = Signal(object)
    # ...these are its keys, by the names of their places,
    given = Signal(object)
    # ...the user wants to sign in there, or not any more,
    wants_sign_in = Signal()
    # ...to begin anew,
    wants_again = Signal()
    # ...or to be rid of it.
    wants_out = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.plug = Plug("")
        self._line: Line | None = None
        self._built: object = None
        self._choices: dict[str, Choice] = {}

        self._name = QLabel()
        self._name.setProperty("kind", "state")
        self._state = words()
        self._where = words(dim=True)
        self._sign_in = QPushButton("サインイン…")
        self._sign_in.setProperty("kind", "main")
        self._sign_in.clicked.connect(self.wants_sign_in)
        self._again = QPushButton("つなぎ直す")
        self._again.clicked.connect(self.wants_again)
        out = QPushButton("消す…")
        out.clicked.connect(self.wants_out)
        buttons = QHBoxLayout()
        for button in (self._sign_in, self._again, out):
            buttons.addWidget(button)
        buttons.addStretch()

        self._keys = QWidget()
        self._key_rows = QFormLayout(self._keys)
        self._key_rows.setContentsMargins(0, 0, 0, 0)
        self._words = QLineEdit()
        self._words.setPlaceholderText("例: ノート、メモ帳")
        self._words.setToolTip(
            "これを言うと、この道具のことだと分かります。いくつかあるときは「、」で区切ります。"
        )
        self._words.setAccessibleName("呼び方")
        self._words.editingFinished.connect(self._words_chosen)
        called = QHBoxLayout()
        called.addWidget(QLabel("ほかの呼び方"))
        called.addWidget(self._words, 1)

        self._about = words(dim=True)
        self._about.setMaximumHeight(64)
        self._tools = QTreeWidget()
        self._tools.setHeaderHidden(True)
        self._tools.setRootIsDecorated(False)
        self._tools.setColumnCount(2)
        self._tools.header().setStretchLastSection(False)
        self._tools.setAccessibleName("道具がしてよいこと")
        self._tools.currentItemChanged.connect(
            lambda item: self._about.setText(item.toolTip(0) if item else "")
        )
        self._none = words("つながると、使える道具がここに並びます。", dim=True)
        self._none.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._readers = QPushButton("見るだけの道具は確認しない")
        self._readers.setToolTip("「見るだけ」かどうかは、道具を作った人がそう書いているだけです。")
        self._readers.clicked.connect(self._trust_readers)

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        for part in (self._name, self._state, self._where):
            column.addWidget(part)
        column.addLayout(buttons)
        column.addWidget(self._keys)
        column.addLayout(called)
        column.addWidget(self._tools, 1)
        column.addWidget(self._none, 1)
        column.addWidget(self._about)
        column.addWidget(self._readers, 0, Qt.AlignmentFlag.AlignLeft)

    def show_plug(self, plug: Plug) -> None:
        if plug.name != self.plug.name:
            self._built = None
            self._about.clear()
        self.plug = plug
        self._name.setText(plug.name)
        self._where.setText(_breakable(plug.where))
        self._words.setText("、".join(plug.words))
        while self._key_rows.rowCount():
            self._key_rows.removeRow(0)
        missing = book.missing(plug)
        for place in plug.places:
            field = _key_field(place, _NOT_THERE if place in missing else _IS_THERE)
            field.returnPressed.connect(partial(self._key_given, place, field))
            save = QPushButton("保存")
            save.clicked.connect(partial(self._key_given, place, field))
            row = QHBoxLayout()
            row.addWidget(field, 1)
            row.addWidget(save)
            self._key_rows.addRow(place, row)
        self._keys.setVisible(bool(plug.places))
        self._show_leaves()

    def show_line(self, line: Line | None, state: str, colour: str) -> None:
        self._line = line
        why = line.why if line else ""
        self._state.setText(f"● {why or state}")
        self._state.setStyleSheet(f"color: {colour}")
        self._again.setVisible(line is not None)
        self._sign_in.setVisible(
            line is not None and (line.status is Status.SIGN_IN or self._sign_in.text() != "サインイン…")
        )
        tools = line.tools if line else ()
        if tools != self._built:
            self._built = tools
            self._build()
            self._tools.setVisible(bool(tools))
            self._none.setVisible(not tools)

    def is_signing_in(self, now: bool) -> None:
        self._sign_in.setText("サインインをやめる" if now else "サインイン…")

    def _build(self) -> None:
        self._tools.clear()
        self._choices = {}
        for known in self._line.tools if self._line else ():
            item = QTreeWidgetItem(
                self._tools, [f"{known.title}（見るだけ）" if known.reads else known.title]
            )
            item.setToolTip(0, f"{known.name}: {known.about}")
            choice = self._choices[known.name] = Choice()
            choice.setAccessibleName(f"{known.title} の許可")
            for leave in Leave:
                choice.addItem(WORDS[leave], leave)
            choice.activated.connect(partial(self._leave_chosen, known.name, choice))
            self._tools.setItemWidget(item, 1, choice)
        self._tools.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._tools.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._show_leaves()

    def _show_leaves(self) -> None:
        tools = self._line.tools if self._line else ()
        for known in tools:
            if choice := self._choices.get(known.name):
                choice.setCurrentIndex(choice.findData(self.plug.leave(known.name, known.print)))
        self._readers.setVisible(
            any(t.reads and self.plug.leave(t.name, t.print) is not Leave.GIVEN for t in tools)
        )

    def _leave_chosen(self, tool: str, choice: Choice, _: int) -> None:
        self._decide({tool: Leave(choice.currentData())})

    def _trust_readers(self) -> None:
        self._decide(
            {known.name: Leave.GIVEN for known in self._line.tools if known.reads} if self._line else {}
        )

    def _decide(self, leaves: Mapping[str, Leave]) -> None:
        prints = {known.name: known.print for known in self._line.tools} if self._line else {}
        self.decided.emit(book.decide(self.plug, leaves, prints))

    def _words_chosen(self) -> None:
        chosen = tuple(word.strip() for word in re.split("[、,，]", self._words.text()) if word.strip())
        if chosen != self.plug.words:
            self.decided.emit(replace(self.plug, words=chosen))

    def _key_given(self, place: str, field: QLineEdit) -> None:
        if key := field.text().strip():
            field.clear()
            self.given.emit({place: key})


class New(QFrame):
    """One that was pasted: what it is, and what it still needs."""

    def __init__(self, plug: Plug) -> None:
        super().__init__()
        self.setProperty("kind", "panel")
        self._plug, self._found = book.put_keys_away(plug)
        self._name = QLineEdit(plug.name)
        self._name.setMaxLength(40)
        self._name.setAccessibleName("名前")
        self._fields = {
            place: _key_field(place, _IS_THERE if self._found.get(place) else _LATER)
            for place in self._plug.places
        }
        form = QFormLayout(self)
        form.setContentsMargins(14, 12, 14, 12)
        form.setSpacing(8)
        form.addRow("名前", self._name)
        form.addRow("アドレス" if plug.url else "動かすもの", words(_breakable(self._plug.where)))
        for place, field in self._fields.items():
            form.addRow(place, field)
        form.addRow(words(_BEWARE_THERE if plug.url else _BEWARE_HERE))

    def taken(self) -> tuple[Plug, dict[str, str]]:
        """What to add, and its keys. Raises BookError if that is not possible."""
        given = {place: field.text().strip() for place, field in self._fields.items()}
        plug = replace(self._plug, name=book.check_name(self._name.text()))
        return plug, {place: key or self._found.get(place, "") for place, key in given.items()}


def _state(plug: Plug, lines: Mapping[str, Line] | None) -> tuple[str, str]:
    if not plug.on:
        return _OFF
    if lines is None:
        return _ASLEEP
    return _STATES[lines[plug.name].status if plug.name in lines else Status.CONNECTING]


def _key_field(place: str, hint: str) -> QLineEdit:
    field = QLineEdit()
    field.setEchoMode(QLineEdit.EchoMode.Password)
    field.setPlaceholderText(hint)
    field.setAccessibleName(place)
    return field


def _breakable(text: str) -> str:
    """A long address may go on in the next line."""
    return "".join(f"{letter}\u200b" if letter in "/\\?&=-_" else letter for letter in text)
