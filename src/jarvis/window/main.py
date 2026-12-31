"""The window: the conversation, and the page on which JARVIS is set up."""

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable
from dataclasses import replace
from functools import partial

from PySide6.QtCore import QByteArray, QCoreApplication, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QDesktopServices,
    QKeyEvent,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import autostart, commands, install, system
from .. import config as settings
from ..app import App
from ..config import Config, ConfigError
from ..core.cloud import PROVIDERS
from ..core.events import (
    Event,
    EventBus,
    Experts,
    IpadsConnected,
    JarvisSaid,
    MicrophoneTurned,
    Panel,
    Preferred,
    Problem,
    Recorded,
    StateChanged,
    Talking,
    WaitsForYes,
)
from ..core.expert import HERE
from ..doctor import doctor
from ..hearing import try_out
from ..home.view import NOTHING
from ..voice.listener import Mode
from . import desktop, markup
from .chat import Conversation, Entry
from .computer import ComputerPage
from .connect import Connecting
from .home import HomePage
from .ipad import Pairing
from .options import Settings
from .plugs import Plugging
from .prepare import Preparation
from .record import RecordPage
from .report import Telling
from .side import Side
from .worker import Job, Worker

log = logging.getLogger(__name__)

_GUIDE = "https://github.com/prak59459-create/jarvis-fanmade#readme"
_AGAIN = "jarvis:again"
# What the right side can show
_CHAT, _HOME, _COMPUTER, _RECORD = range(4)
_VIEWS = ("会話", "家電", "パソコン", "記録")
# So much of what JARVIS says is shown below the other pages.
_LONGEST = 160
_STOPPED = "中止しました。"
# JARVIS gives the memory back at the end, which takes a few seconds.
_PATIENCE = 20_000


class Link:
    """The window as JARVIS sees it, over in its own thread. See `jarvis.app.Screen`."""

    help = f"ボタンのほかに、次のように入力しても動かせます。\n{commands.listed()}"
    interactive = True

    def __init__(
        self, bus: EventBus, show: Callable[[Event], None], note: Callable[[str, bool], None]
    ) -> None:
        self._typed: asyncio.Queue[str] = asyncio.Queue()
        self._note = note
        bus.subscribe(show)

    def note(self, text: str, *, passing: bool = False) -> None:
        self._note(text, passing)

    async def lines(self) -> AsyncGenerator[str]:
        while True:
            yield await self._typed.get()

    def type(self, line: str) -> None:
        self._typed.put_nowait(line)


class Window(QMainWindow):
    """Only one thing is done at a time: JARVIS runs, or it is set up, checked or tried out."""

    # The user has closed it. It may still take a moment until everything has ended.
    closing = Signal()

    def __init__(self, config: Config, *, voice: bool = True, standby: bool = False) -> None:
        super().__init__()
        self.setWindowTitle("JARVIS")
        self.resize(1000, 680)
        self.setMinimumSize(760, 560)
        self._config = config
        self._with_voice = voice
        self._standby = standby
        self._worker = Worker()
        self._job: Job | None = None
        # What to do as soon as the present job is over
        self._next: Callable[[], None] | None = None
        self._app: App | None = None
        self._link: Link | None = None
        self._dialog: Settings | None = None
        self._pairing: Pairing | None = None
        self._connecting: Connecting | None = None
        self._plugging: Plugging | None = None
        self._ipads = 0
        self._experts = Experts(config.expert.model, ())
        self._first = config.cloud.first
        self._chosen = ""
        self._gone = False

        self._side = Side()
        self._chat = Conversation()
        self._home = HomePage()
        self._computer = ComputerPage()
        self._looking: Job | None = None
        self._record = RecordPage()
        self._entry = Entry()
        self._page = Preparation()
        self._pages = QStackedWidget()
        self._pages.addWidget(self._conversation_page())
        self._pages.addWidget(self._page)
        self.setCentralWidget(self._pages)

        self._side.quiet.connect(lambda: self._to_app(lambda app: app.quiet()))
        self._side.halt.connect(lambda: self._type("/stop"))
        self._side.turned.connect(lambda mode: self._to_app(lambda app: app.turn_microphone(mode)))
        self._side.wants_levels.connect(self._measure)
        self._entry.sent.connect(self._send)
        self._home.touched.connect(self._touch)
        self._home.wants_setup.connect(self.open_home)
        self._computer.wants_state.connect(self._look_at_computer)
        self._computer.wants_network.connect(self._look_at_network)
        self._record.takes_back.connect(lambda number: self._to_app(lambda app: app.take_back(number)))
        self._record.cleared.connect(lambda: self._to_app(lambda app: app.clear_record()))
        for place in (self._chat, self._page.report):
            place.followed.connect(self._follow)
        self._page.wanted.connect(self._want)
        self._page.stopped.connect(self._stop_work)
        self._page.left.connect(self._leave_page)
        self._places = QSettings(
            str(settings.home() / "data" / "window.ini"), QSettings.Format.IniFormat, self
        )
        if isinstance(place := self._places.value("place"), QByteArray):
            self.restoreGeometry(place)
        for keys, action in (("Esc", self._side.quiet), ("Shift+Esc", self._side.halt)):
            QShortcut(QKeySequence(keys), self).activated.connect(action)

    # What the user sees first

    def begin(self, *, prepare: bool = False) -> None:
        """Starts JARVIS, or shows how to set it up if something is missing."""
        if prepare or install.missing(self._config):
            self._prepare()
        else:
            self.start_jarvis()

    def start_jarvis(self) -> None:
        self._pages.setCurrentIndex(0)
        self._entry.setFocus()
        if self._app:
            return

        def there(bus: EventBus) -> Link:
            return Link(
                bus,
                lambda event: self._worker.tell(partial(self._show, event)),
                lambda text, passing: self._worker.tell(partial(self._note, text, passing)),
            )

        def screen(bus: EventBus) -> Link:
            self._link = there(bus)
            return self._link

        self._side.claps = self._config.mic.claps
        self._side.begin()
        self._who.setEnabled(False)
        self._first = self._config.cloud.first
        self._app = App(self._config, voice=self._with_voice, standby=self._standby, screen=screen)
        # Only the first time: whoever comes from the settings is here to talk.
        self._standby = False
        self._job = Job(self._worker, self._app.run(), self._jarvis_ended)

    # JARVIS

    def _show(self, event: Event) -> None:
        match event:
            case StateChanged(state=state):
                self._side.become(state)
            case Talking(now=now):
                self._side.talk(now)
            case MicrophoneTurned(mode=mode):
                self._side.turn(Mode(mode) if mode else None)
                self._side.is_ready()
                self._who.setEnabled(True)
            case Experts():
                self._experts = event
                self._show_who_answers()
            case Preferred(who=who):
                self._first = who
                self._show_who_answers()
                if who == self._chosen:
                    self._remember_choice(who)
            case IpadsConnected(count=count):
                self._show_ipads(count)
            case WaitsForYes(now=now):
                self._yes_or_no.setVisible(now)
            case Panel(name="home", content=content):
                self._home.show_home(content)
            case Panel():
                # The weather is for the iPad.
                pass
            case Recorded():
                self._look_at_record()
            case _:
                if isinstance(event, Problem):
                    self._side.tell("")
                if isinstance(event, Problem | JarvisSaid):
                    self._show_latest(event.text)
                self._chat.show_event(event)

    def _note(self, text: str, passing: bool) -> None:
        self._side.tell(text if passing else "")
        if not passing:
            self._chat.note(text)

    def _jarvis_ended(self, job: Job) -> None:
        self._app = self._link = None
        self._side.rest("")
        self._who.setEnabled(False)
        self._yes_or_no.hide()
        self._home.show_home(NOTHING)
        self._computer.show_state(None)
        self._show_ipads(0)
        if not self._go_on():
            if not job.error:
                # The user has typed /quit.
                self.close()
                return
            self._side.rest("", trouble=True)
            self._chat.show_event(
                Problem(f"JARVIS が止まりました: {job.error}\n詳しくは data/logs/jarvis.log にあります。")
            )
            self._chat.note_html(f'<a href="{_AGAIN}">もう一度起動する</a>')

    def _send(self, text: str) -> None:
        self._chat.go_to_end()
        self._type(text)

    def _touch(self, id: str, action: str, value: object, agreed: bool) -> None:
        self._to_app(lambda app: app.touch(id, action, value, agreed))

    def _look_at_computer(self) -> None:
        if self._app and not (self._looking and self._looking.running):
            self._looking = Job(
                self._worker, self._app.look_at_computer(), lambda job: self._computer.show_state(job.result)
            )

    def _look_at_network(self) -> None:
        if self._app:
            network = self._app.look_at_network()
            Job(self._worker, network, lambda job: self._computer.show_network(job.result or str(job.error)))

    def _look_at_record(self) -> None:
        """Only while it is looked at: it changes with everything that JARVIS does."""
        if self._app and self._views.currentIndex() == _RECORD:
            Job(self._worker, self._app.record(), lambda job: self._record.show_entries(job.result or ()))

    def _answer(self, text: str) -> None:
        self._yes_or_no.hide()
        self._send(text)

    def _type(self, line: str) -> None:
        if self._link:
            self._worker.do(self._link.type, line)

    def _to_app(self, call: Callable[[App], object]) -> None:
        if self._app:
            self._worker.do(call, self._app)

    def _measure(self) -> None:
        if self._app:
            self._side.hear(*self._app.levels())

    # One job after another

    def _after(self, then: Callable[[], None]) -> None:
        """Does this as soon as nothing else is being done."""
        if not self._job:
            then()
            return
        self._next = then
        self._job.stop()

    def _go_on(self) -> bool:
        """The job is over. Does what was to come after it; False if there is nothing."""
        self._job = None
        then, self._next = self._next, None
        if then:
            then()
        return then is not None

    # The setup

    def _prepare(self, why: str = "") -> None:
        config, project = self._config, settings.home()
        self._page.report.clear()
        if not self._app:
            missing = install.missing(config)
            self._page.show_config(config, icon=missing, autostart=autostart.is_on(project))
            self._look_for_gpu(missing)
        else:
            self._page.show_config(config, icon=False, autostart=autostart.is_on(project))
            self._look_for_gpu(False)
        self._page.work(False, back=self._app is not None)
        self._page.report.say(why)
        self._pages.setCurrentIndex(1)

    def _look_for_gpu(self, choose: bool) -> None:
        async def look() -> system.Gpu | None:
            return await asyncio.to_thread(system.gpu)

        Job(self._worker, look(), lambda job: self._page.show_gpu(job.result, choose=choose))

    def _want(self, what: str) -> None:
        self._page.report.clear()
        if what == "install" and not self._take_choices():
            return
        self._page.work(True)
        if self._app:
            self._page.report.say("JARVIS を止めています…")
        self._after(lambda: self._work(what))

    def _take_choices(self) -> bool:
        """What was chosen on the page of the setup is written down; False if that is not possible."""
        page, project = self._page, settings.home()
        try:
            if page.place != self._config.models_path:
                install.leave(self._config.models_path)
            self._config = settings.change({"models_path": page.place, "expert.model": page.model})
            if page.wants_autostart != autostart.is_on(project):
                if page.wants_autostart:
                    autostart.switch_on(project)
                else:
                    autostart.switch_off()
        except (ConfigError, autostart.NotPossible, OSError) as error:
            page.report.say(str(error))
            return False
        return True

    def _work(self, what: str) -> None:
        self._page.report.clear()
        telling, config = Telling(self._worker, self._page.report), self._config
        match what:
            case "install":
                self._make_icon()
                work = install.install(config, telling, tidy=self._page.tidy)
            case "check":
                work = doctor(config, telling)
            case _:
                work = try_out(config, telling)
        self._job = Job(self._worker, work, self._work_over)

    def _make_icon(self) -> None:
        if self._page.wants_icon:
            try:
                desktop.make_icon()
            except OSError as error:
                self._page.report.say(f"デスクトップにアイコンを置けません: {error}")

    def _work_over(self, job: Job) -> None:
        self._page.work(False)
        self._page.is_done(self._config)
        if job.error:
            self._page.report.say(f"止まりました: {job.error}\n詳しくは data/logs/jarvis.log にあります。")
        elif job.result is None:
            self._page.report.say(_STOPPED)
        self._go_on()

    def _leave_page(self) -> None:
        if self._page.changed:
            box = QMessageBox(self)
            box.setText("置き場所や AI モデルを変えるには、準備が必要です。")
            begin = box.addButton("準備を始める", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("変えずに戻る", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is begin:
                self._want("install")
                return
        self.start_jarvis()

    def _stop_work(self) -> None:
        self._page.is_stopping()
        if self._app:
            # JARVIS is still on its way out. What was to come after it does not begin.
            self._next = self._not_begun
        elif self._job:
            self._job.stop()

    def _not_begun(self) -> None:
        self._page.work(False)
        self._page.is_done(self._config)
        self._page.report.say(_STOPPED)

    # The settings

    def open_settings(self, tab: str = "") -> None:
        if not self._dialog:
            sample = self._app.sample if self._app else None
            self._dialog = Settings(self._config, partial(Job, self._worker), sample, self)
            self._dialog.elsewhere.connect(self._go_elsewhere)
            self._dialog.finished.connect(self._settings_closed)
            self._dialog.setModal(True)
        self._dialog.go_to(tab)
        self._dialog.show()

    def _settings_closed(self, how: int) -> None:
        dialog, self._dialog = self._dialog, None
        if not dialog:
            return
        dialog.deleteLater()
        before = self._config
        if how == QDialog.DialogCode.Accepted:
            self._config = settings.load()
        if self._config == before and not dialog.keys_changed:
            return
        now = self._config
        if replace(before, allow=now.allow, pc=now.pc) == now and not dialog.keys_changed:
            # There is no need to start JARVIS again for that.
            self._to_app(lambda app: app.allow(now.allow))
            self._to_app(lambda app: app.let_into(now.pc))
            return
        if self._config.expert.model != before.expert.model and not dialog.has(self._config.expert.model):
            self._prepare("選んだ AI モデルを入れるには、「準備を始める」を押してください。")
        elif self._app:
            self._after(self.start_jarvis)

    def open_pairing(self) -> None:
        self._pairing = pairing = Pairing(self._config, partial(Job, self._worker), self)
        pairing.changed.connect(self._ipad_changed)
        pairing.finished.connect(self._pairing_closed)
        pairing.show_ipads(self._ipads)
        pairing.setModal(True)
        pairing.show()

    def open_home(self) -> None:
        self._connecting = dialog = Connecting(self._config, self._worker, self)
        dialog.changed.connect(self._home_changed)
        dialog.chosen.connect(lambda: self._to_app(lambda app: app.look_at_home_again()))
        dialog.finished.connect(dialog.deleteLater)
        dialog.setModal(True)
        dialog.show()

    def open_plugs(self) -> None:
        self._plugging = dialog = Plugging(
            self._worker, lambda: self._app.plugged if self._app else None, self
        )
        dialog.changed.connect(lambda name: self._to_app(lambda app: app.plug_in(name)))
        dialog.finished.connect(dialog.deleteLater)
        dialog.setModal(True)
        dialog.show()

    def _home_changed(self, config: Config) -> None:
        self._config = config
        self._to_app(lambda app: app.connect_home(config.home))

    def _pairing_closed(self) -> None:
        if self._pairing:
            self._pairing.deleteLater()
            self._pairing = None

    def _ipad_changed(self, config: Config) -> None:
        """There is no need to start JARVIS again for that."""
        self._config = config
        self._to_app(lambda app: app.let_ipad_in(config.ipad))

    def _show_ipads(self, count: int) -> None:
        self._ipads = count
        self._there.setVisible(count > 0)
        if self._pairing:
            self._pairing.show_ipads(count)

    def _go_elsewhere(self, where: str) -> None:
        if self._job and not self._app:
            # It is on that page that something is being done. It goes on.
            return
        self._prepare()
        if where == "hear":
            self._want("hear")

    # What can be clicked

    def _follow(self, link: str) -> None:
        if link == _AGAIN:
            self.start_jarvis()
        elif link == markup.SETUP:
            self._prepare()
        elif link == markup.HOME:
            self.open_home()
        elif link == markup.PLUGS:
            self.open_plugs()
        elif link.startswith(markup.SETTINGS):
            self.open_settings(link.removeprefix(markup.SETTINGS))
        elif link.startswith(("https://", "http://")):
            QDesktopServices.openUrl(QUrl(link))

    def _show_who_answers(self) -> None:
        names = {HERE: "手元のモデル", "cloud": "クラウドの AI"} | {p.id: p.name for p in PROVIDERS.values()}
        self._who.setText(f"答える AI: {names[self._first]}  ▾")
        menu = QMenu(self)
        group = QActionGroup(menu)
        there = [(HERE, f"手元のモデル（{self._experts.here}）")]
        if self._experts.services:
            there += [("cloud", "クラウドの AI（自動で選ぶ）"), *self._experts.services]
        for who, name in there:
            action = QAction(name, group, checkable=True, checked=who == self._first)
            action.triggered.connect(partial(self._choose, who))
            menu.addAction(action)
        if not self._experts.services:
            menu.addSeparator()
            menu.addAction("クラウドの AI を使えるようにする…", lambda: self.open_settings("クラウド"))
        before = self._who.menu()
        self._who.setMenu(menu)
        if before:
            before.deleteLater()

    def _choose(self, who: str) -> None:
        self._chosen = who
        self._to_app(lambda app: app.choose(who))
        # It is shown once JARVIS has agreed.
        self._show_who_answers()

    def _remember_choice(self, who: str) -> None:
        self._chosen = ""
        try:
            self._config = settings.change({"cloud.first": who})
        except (ConfigError, OSError) as error:
            log.warning("the choice is not kept: %s", error)

    # The page with the conversation

    def _conversation_page(self) -> QWidget:
        self._who = QToolButton()
        self._who.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._who.setToolTip("最初に答える AI を選びます")
        self._show_who_answers()
        more = QToolButton()
        more.setText("メニュー  ▾")
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(more)
        menu.addAction("設定…", self.open_settings)
        menu.addAction("iPad をつなぐ…", self.open_pairing)
        menu.addAction("家電をつなぐ…", self.open_home)
        menu.addAction("道具を足す…", self.open_plugs)
        menu.addAction("準備と点検…", self._prepare)
        menu.addAction("聞こえ方を確かめる…", lambda: self._go_elsewhere("hear"))
        menu.addSeparator()
        menu.addAction("クラウドの AI を使った回数", lambda: self._type("/usage"))
        menu.addAction("使い方", lambda: QDesktopServices.openUrl(QUrl(_GUIDE)))
        menu.addSeparator()
        menu.addAction("終了", self.close)
        more.setMenu(menu)
        self._there = QLabel("● iPad とつながっています")
        self._there.setProperty("kind", "dim")
        self._there.hide()
        self._latest = QLabel()
        self._latest.setProperty("kind", "latest")
        self._latest.setWordWrap(True)
        self._latest.setTextFormat(Qt.TextFormat.PlainText)
        self._latest.hide()
        self._views = QStackedWidget()
        tabs = QHBoxLayout()
        tabs.setSpacing(0)
        self._tabs = QButtonGroup(self)
        for number, (name, view) in enumerate(
            zip(_VIEWS, (self._chat, self._home, self._computer, self._record), strict=True)
        ):
            tab = QPushButton(name)
            tab.setCheckable(True)
            tab.setProperty("kind", "tab")
            tab.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            tab.setShortcut(QKeySequence(f"Ctrl+{number + 1}"))
            tab.setToolTip(f"{name}（Ctrl+{number + 1}）")
            self._tabs.addButton(tab, number)
            self._views.addWidget(view)
            tabs.addWidget(tab)
        self._tabs.button(_CHAT).setChecked(True)
        self._tabs.idClicked.connect(self._go_to)
        head = QHBoxLayout()
        head.addLayout(tabs)
        head.addStretch()
        head.addWidget(more)
        for part in (self._there, self._who):
            self._side.put(part)

        # There as long as JARVIS waits for it. It can also be said or typed.
        self._yes_or_no = QWidget()
        answers = QHBoxLayout(self._yes_or_no)
        answers.setContentsMargins(0, 0, 0, 0)
        for text, kind in (("はい", "main"), ("いいえ", "")):
            answer = QPushButton(text)
            answer.setProperty("kind", kind)
            answer.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            answer.clicked.connect(partial(self._answer, text))
            answers.addWidget(answer)
        answers.addStretch()
        self._yes_or_no.hide()

        send = QPushButton("送信")
        send.setProperty("kind", "main")
        send.clicked.connect(self._entry.send)
        entry = QHBoxLayout()
        entry.addWidget(self._entry, 1)
        entry.addWidget(send, 0, Qt.AlignmentFlag.AlignBottom)

        right = QVBoxLayout()
        right.setContentsMargins(12, 12, 14, 14)
        right.setSpacing(10)
        right.addLayout(head)
        right.addWidget(self._views, 1)
        right.addWidget(self._latest)
        right.addWidget(self._yes_or_no)
        right.addLayout(entry)
        line = QFrame()
        line.setFixedWidth(1)
        line.setProperty("kind", "line")
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self._side)
        row.addWidget(line)
        row.addLayout(right, 1)
        return page

    def _go_to(self, view: int) -> None:
        self._views.setCurrentIndex(view)
        self._latest.hide()
        self._look_at_record()

    def _show_latest(self, text: str) -> None:
        """What JARVIS says is seen even while the home is looked at."""
        if self._views.currentIndex() != _CHAT and text:
            self._latest.setText(text if len(text) < _LONGEST else f"{text[:_LONGEST]}…（続きは「会話」に）")
            self._latest.show()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # Whoever begins to type wants to talk, wherever they have clicked before.
        text = event.text()
        if self._pages.currentIndex() == 0 and text and text.isprintable():
            self._entry.setFocus()
            self._entry.insertPlainText(text)
        else:
            super().keyPressEvent(event)

    def come_forward(self, what: str = "show") -> None:
        """Somebody has started JARVIS once more."""
        if self.isMinimized() or not self.isVisible():
            self.showNormal()
        self.raise_()
        self.activateWindow()
        if what == "setup" and self._pages.currentIndex() == 0:
            self._prepare()

    def tell_failure(self, error: BaseException) -> None:
        self._chat.show_event(
            Problem(f"画面で問題が起きました: {error}\n詳しくは data/logs/jarvis.log にあります。")
        )

    # The end

    def closeEvent(self, event: QCloseEvent) -> None:
        self.closing.emit()
        self._places.setValue("place", self.saveGeometry())
        if self._job and not self._gone:
            # The window goes at once; the rest needs a moment.
            event.ignore()
            self.hide()
            self._after(self._leave)
            QTimer.singleShot(_PATIENCE, self._leave)
        else:
            self._leave()

    def _leave(self) -> None:
        if not self._gone:
            self._gone = True
            self._worker.close()
            QCoreApplication.exit(0)
