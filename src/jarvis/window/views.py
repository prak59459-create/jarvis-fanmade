"""The conversation, and beside it the pages that show what JARVIS has its hands on and what it keeps."""

from collections.abc import Callable, Coroutine
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..app import App
from ..core.events import ErrandOver, Event, JarvisSaid, Panel, Problem, Recorded, Remembered
from ..core.hands import CannotDo
from ..home.view import NOTHING
from ..memory.notes import Kind, Note
from .chat import Conversation
from .computer import ComputerPage
from .home import HomePage
from .later import LaterPage
from .memory import MemoryPage, Writing
from .record import RecordPage
from .worker import Job, Worker

CHAT, HOME, COMPUTER, LATER, MEMORY, RECORD = range(6)
_NAMES = ("会話", "家電", "パソコン", "予約", "記憶", "記録")
# The page of the settings that belongs to what JARVIS does by itself, and to what it keeps in mind
_SETTINGS = "記憶と提案"
# So much of what JARVIS says is shown below the other pages.
_LONGEST = 160


class Views(QWidget):
    """One of them is seen at a time. What is clicked there goes to JARVIS, which has a thread of its own."""

    # A link was clicked.
    followed = Signal(str)
    wants_home = Signal()
    wants_settings = Signal(str)

    def __init__(self, worker: Worker, corner: QWidget) -> None:
        """`corner` stands at the other end of the row with the names."""
        super().__init__()
        self._worker = worker
        self._app: App | None = None
        self._ready = False
        self._looking: Job | None = None
        self.chat = Conversation()
        self.home = HomePage()
        self.computer = ComputerPage()
        self.later = LaterPage()
        self.memory = MemoryPage()
        self.record = RecordPage()

        self.tabs = QButtonGroup(self)
        self._stack = QStackedWidget()
        head = QHBoxLayout()
        head.setSpacing(0)
        pages = (self.chat, self.home, self.computer, self.later, self.memory, self.record)
        for number, (name, page) in enumerate(zip(_NAMES, pages, strict=True)):
            tab = QPushButton(name)
            tab.setCheckable(True)
            tab.setProperty("kind", "tab")
            tab.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            tab.setShortcut(QKeySequence(f"Ctrl+{number + 1}"))
            tab.setToolTip(f"{name}（Ctrl+{number + 1}）")
            self.tabs.addButton(tab, number)
            self._stack.addWidget(page)
            head.addWidget(tab)
        self.tabs.button(CHAT).setChecked(True)
        self.tabs.idClicked.connect(self._go_to)
        head.addStretch()
        head.addWidget(corner)
        self._latest = QLabel()
        self._latest.setProperty("kind", "latest")
        self._latest.setWordWrap(True)
        self._latest.setTextFormat(Qt.TextFormat.PlainText)
        self._latest.hide()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        column.addLayout(head)
        column.addWidget(self._stack, 1)
        column.addWidget(self._latest)

        for place in (self.chat, self.record):
            place.followed.connect(self.followed)
        self._listen_to_what_is_there()
        self._listen_to_later()
        self._listen_to_memory()

    def _listen_to_what_is_there(self) -> None:
        self.home.touched.connect(
            lambda id, action, value, agreed: self._do(lambda app: app.touch(id, action, value, agreed))
        )
        self.home.wants_setup.connect(self.wants_home)
        self.computer.wants_state.connect(self._look_at_computer)
        self.computer.wants_network.connect(self._look_at_network)

    def _listen_to_later(self) -> None:
        page = self.later
        page.wanted.connect(self._plan)
        page.dropped.connect(lambda number: self._do(lambda app: app.drop_rule(number)))
        page.paused.connect(lambda number, now: self._do(lambda app: app.pause_rule(number, now)))
        page.hushed.connect(lambda now: self._do(lambda app: app.hush(now)))
        page.allowed_again.connect(lambda about: self._do(lambda app: app.initiative.allow_again(about)))
        page.wants_settings.connect(lambda: self.wants_settings.emit(_SETTINGS))

    def _listen_to_memory(self) -> None:
        page, record = self.memory, self.record
        page.wants_state.connect(self._look_at_memory)
        page.wants_to_write.connect(self._write_down)
        page.dropped.connect(lambda number: self._do(lambda app: app.forget(number)))
        page.cleared.connect(lambda: self._do(lambda app: app.forget_all()))
        page.wants_settings.connect(lambda: self.wants_settings.emit(_SETTINGS))
        record.turned.connect(self._look_at_record)
        record.takes_back.connect(lambda number: self._do(lambda app: app.take_back(number)))
        record.cleared.connect(lambda: self._do(lambda app: app.clear_record()))
        record.dropped.connect(lambda number: self._do(lambda app: app.archive.memory.drop_request(number)))
        record.requests_cleared.connect(lambda: self._do(lambda app: app.archive.memory.drop_requests()))

    # JARVIS

    def begin(self, app: App) -> None:
        """This one is starting."""
        self._app = app

    def is_ready(self) -> None:
        """It can be asked, and told what to do."""
        self._ready = True
        self.later.wake(True)
        self._look_again()

    def end(self) -> None:
        """It is not there any more."""
        self._app, self._ready = None, False
        self.home.show_home(NOTHING)
        self.computer.show_state(None)
        self.later.wake(False)
        self.memory.show_kept(None)

    def show_event(self, event: Event) -> None:
        match event:
            case Panel(name="home", content=content):
                self.home.show_home(content)
            case Panel(name="later", content=content):
                self.later.show_rules(content)
            case Panel(name="suggest", content=content):
                self.later.show_suggest(content)
            case Panel():
                # The weather is for the iPad.
                pass
            case Recorded() | ErrandOver():
                self._look_at_record()
            case Remembered():
                self._look_at_memory()
                self._look_at_record()
            case _:
                if isinstance(event, Problem | JarvisSaid):
                    self._show_latest(event.text)
                self.chat.show_event(event)

    def _do(self, call: Callable[[App], object]) -> None:
        if self._app:
            self._worker.do(call, self._app)

    def _ask(self, work: Coroutine[Any, Any, str], then: Callable[[str, bool], None]) -> None:
        """Has something done that may not be possible. `then` hears in words what came of it, and whether it was."""

        def over(job: Job) -> None:
            then(*(job.result or (f"うまくいきませんでした: {job.error}", False)))

        Job(self._worker, _tried(work), over)

    # What is looked at. Nobody asks for what nobody sees.

    def _go_to(self, view: int) -> None:
        self._stack.setCurrentIndex(view)
        self._latest.hide()
        self._look_again()

    def _sees(self, view: int) -> bool:
        return self._ready and self._stack.currentIndex() == view

    def _look_again(self) -> None:
        self._look_at_memory()
        self._look_at_record()

    def _look_at_computer(self) -> None:
        if self._app and not (self._looking and self._looking.running):
            self._looking = Job(
                self._worker, self._app.look_at_computer(), lambda job: self.computer.show_state(job.result)
            )

    def _look_at_network(self) -> None:
        if self._app:
            network = self._app.look_at_network()
            Job(self._worker, network, lambda job: self.computer.show_network(job.result or str(job.error)))

    def _look_at_record(self) -> None:
        if not self._app or not self._sees(RECORD):
            return
        page = self.record
        if page.looks_at_requests:
            Job(self._worker, self._app.requests(), lambda job: page.show_requests(job.result or ()))
        else:
            Job(self._worker, self._app.record(), lambda job: page.show_entries(job.result or ()))

    def _look_at_memory(self) -> None:
        if self._app and self._sees(MEMORY):
            Job(self._worker, self._app.kept(), lambda job: self.memory.show_kept(job.result))

    def _show_latest(self, text: str) -> None:
        """What JARVIS says is seen even while another page is looked at."""
        if self._stack.currentIndex() != CHAT and text:
            self._latest.setText(text if len(text) < _LONGEST else f"{text[:_LONGEST]}…（続きは「会話」に）")
            self._latest.show()

    # What is written on a page. The answer stands there, too.

    def _plan(self, text: str) -> None:
        if self._app:
            self._ask(
                self._app.plan_later(text),
                lambda said, done: self.later.answer(said, understood=done),
            )

    def _write_down(self, note: Note | None) -> None:
        dialog = Writing(note, self)

        def wanted(text: str, kind: Kind, shared: bool) -> None:
            if self._app:
                number = note.id if note else 0
                self._ask(self._app.write_down(text, kind, shared=shared, instead_of=number), kept)

        def kept(said: str, done: bool) -> None:
            if done:
                dialog.accept()
            else:
                dialog.refuse(said)

        dialog.wanted.connect(wanted)
        dialog.finished.connect(dialog.deleteLater)
        dialog.setModal(True)
        dialog.show()


async def _tried(work: Coroutine[Any, Any, str]) -> tuple[str, bool]:
    try:
        return await work, True
    except CannotDo as why:
        return str(why), False
