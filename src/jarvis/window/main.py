"""The window: the conversation, and the page on which JARVIS is set up."""

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, Callable
from dataclasses import replace
from functools import partial
from typing import IO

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
    QApplication,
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
from ..backup import copies
from ..backup.copies import Copy
from ..config import Config, ConfigError
from ..core.cloud import PROVIDERS
from ..core.events import (
    Errands,
    Event,
    EventBus,
    Experts,
    IpadsConnected,
    MicrophoneTurned,
    Preferred,
    Problem,
    Rings,
    StateChanged,
    Talking,
    WaitsForYes,
)
from ..core.expert import HERE
from ..doctor import doctor
from ..guard import Fall, Guard
from ..hearing import try_out
from ..voice.listener import Mode
from . import desktop, markup
from .chat import Entry
from .connect import Connecting
from .copies import Copying
from .ipad import Pairing
from .options import Settings
from .plugs import Plugging
from .prepare import Preparation
from .pulse import Pulse
from .report import Telling
from .ringing import Ringing
from .side import Side
from .views import Views
from .worker import Job, Worker

log = logging.getLogger(__name__)

_GUIDE = "https://github.com/prak59459-create/jarvis-fanmade#readme"
_AGAIN = "jarvis:again"
_STOPPED = "中止しました。"
# JARVIS gives the memory back at the end, which takes a few seconds.
_PATIENCE = 20_000
# If JARVIS stops by mistake, it begins again after so many seconds. If it does so once more within ten minutes after
# the last time, the user has to see to it.
_BEGINS_AGAIN = (5, 30, 120)
_GOES_WELL = 600.0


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
        self._copying: Copying | None = None
        self._ipads = 0
        self._experts = Experts(config.expert.model, ())
        self._first = config.cloud.first
        self._chosen = ""
        self._gone = False
        # Whether JARVIS only waits to be called
        self._waits = False
        # When it has stopped by mistake, and what starts it again after that
        self._stops: list[float] = []
        self._again = QTimer(self, singleShot=True)
        self._again.timeout.connect(self._begin_again)

        self._side = Side()
        self._views = Views(self._worker, self._menu())
        self._chat = self._views.chat
        self._ringing = Ringing()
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
        self._ringing.stopped.connect(lambda: self._to_app(lambda app: app.quiet()))
        self._ringing.put_off.connect(lambda seconds: self._to_app(lambda app: app.put_off(seconds)))
        self._views.wants_home.connect(self.open_home)
        self._views.wants_settings.connect(self.open_settings)
        for place in (self._views, self._page.report):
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
        self._views.begin(self._app)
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
                self._waits = mode == Mode.STANDBY
                self._side.turn(Mode(mode) if mode else None)
                self._side.is_ready()
                self._who.setEnabled(True)
                self._views.is_ready()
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
            case Errands(now=errands):
                self._side.work_on(errands)
            case Rings():
                self._ring(event)
            case _:
                if isinstance(event, Problem):
                    self._side.tell("")
                self._views.show_event(event)

    def _ring(self, call: Rings) -> None:
        self._ringing.show_call(call)
        if call.tone:
            # It shows in the task bar, without taking the keyboard from whatever the user is doing.
            QApplication.alert(self)

    def _note(self, text: str, passing: bool) -> None:
        self._side.tell(text if passing else "")
        if not passing:
            self._chat.note(text)

    def _jarvis_ended(self, job: Job) -> None:
        self._app = self._link = None
        self._side.rest("")
        self._who.setEnabled(False)
        self._yes_or_no.hide()
        self._ring(Rings())
        self._views.end()
        self._show_ipads(0)
        if not self._go_on():
            if not job.error:
                # The user has typed /quit.
                self.close()
                return
            self._side.rest("", trouble=True)
            self._stopped_by_mistake(job.error)

    def _stopped_by_mistake(self, error: Exception) -> None:
        now = time.monotonic()
        self._stops = [*(at for at in self._stops if now - at < _GOES_WELL), now]
        what = "JARVIS が止まりました"
        if len(self._stops) <= len(_BEGINS_AGAIN):
            seconds = _BEGINS_AGAIN[len(self._stops) - 1]
            what = f"JARVIS が止まったので、{seconds} 秒後に起動し直します"
            self._again.start(seconds * 1000)
        self._chat.show_event(Problem(f"{what}: {error}\n詳しくは data/logs/jarvis.log にあります。"))
        self._chat.note_html(f'<a href="{_AGAIN}">今すぐ起動する</a>')

    def _begin_again(self) -> None:
        if not self._job and not self._gone and self._pages.currentIndex() == 0:
            # Nobody has called it.
            self._standby = self._waits
            self.start_jarvis()

    def _send(self, text: str) -> None:
        self._chat.go_to_end()
        self._type(text)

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
        if self._side.ready and _goes_on(before, now) and not dialog.keys_changed:
            self._to_app(lambda app: app.change(now))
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

    def open_copies(self) -> None:
        self._copying = dialog = Copying(self._config, self._worker, self)
        dialog.changed.connect(self._copies_changed)
        dialog.wanted.connect(self._go_back_to)
        dialog.finished.connect(dialog.deleteLater)
        dialog.setModal(True)
        dialog.show()

    def _copies_changed(self, config: Config) -> None:
        self._config = config
        self._to_app(lambda app: app.change(config))

    def _go_back_to(self, copy: Copy, memory: bool, setup: bool) -> None:
        """Ends JARVIS, makes everything as it was in the copy, and starts it again."""
        if self._copying:
            self._copying.reject()
        if self._job and not self._app:
            self._chat.note("今していることが終わってから、もう一度選んでください。")
            return

        def over(job: Job) -> None:
            self._job = None
            if job.error:
                self._chat.show_event(Problem(f"控えに戻せません。{job.error}"))
            else:
                self._config = settings.load()
                self._chat.note(f"{copy.called} の控えに戻しました。")
            if not self._go_on():
                self.begin()

        def work() -> None:
            self._side.tell("控えに戻しています…")
            going_back = partial(copies.take_back, copy, memory=memory, setup=setup)
            self._job = Job(self._worker, asyncio.to_thread(going_back), over)

        self._after(work)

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
        elif link == markup.COPIES:
            self.open_copies()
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

    def _menu(self) -> QToolButton:
        more = QToolButton()
        more.setText("メニュー  ▾")
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(more)
        menu.addAction("設定…", self.open_settings)
        menu.addAction("iPad をつなぐ…", self.open_pairing)
        menu.addAction("家電をつなぐ…", self.open_home)
        menu.addAction("道具を足す…", self.open_plugs)
        menu.addAction("控えと引っ越し…", self.open_copies)
        menu.addAction("準備と点検…", self._prepare)
        menu.addAction("聞こえ方を確かめる…", lambda: self._go_elsewhere("hear"))
        menu.addSeparator()
        menu.addAction("クラウドの AI を使った回数", lambda: self._type("/usage"))
        menu.addAction("使い方", lambda: QDesktopServices.openUrl(QUrl(_GUIDE)))
        menu.addSeparator()
        menu.addAction("終了", self.close)
        more.setMenu(menu)
        return more

    def _conversation_page(self) -> QWidget:
        self._who = QToolButton()
        self._who.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._who.setToolTip("最初に答える AI を選びます")
        self._show_who_answers()
        self._there = QLabel("● iPad とつながっています")
        self._there.setProperty("kind", "dim")
        self._there.hide()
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
        right.addWidget(self._ringing)
        right.addWidget(self._views, 1)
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

    def tell_fall(self, fall: Fall) -> None:
        """This JARVIS is here because the one before it has crashed."""
        self._chat.show_event(Problem(fall.told))

    def feel_pulse(self, guard: Guard, crashes: IO[str]) -> Pulse:
        """With this it shows if JARVIS hangs, and somebody brings it back."""
        return Pulse(
            *(self._worker, guard, crashes),
            guarded=lambda: self._config.comes_back,
            seen=lambda: self.isVisible() and not self.isMinimized(),
        )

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


def _goes_on(before: Config, now: Config) -> bool:
    """Whether JARVIS can take over what was changed without starting again."""
    memory = replace(now.memory, model=before.memory.model)
    same = replace(
        *(before,),
        **{name: getattr(now, name) for name in ("comes_back", "allow", "pc", "later", "suggest", "backup")},
        memory=memory,
    )
    return same == now
