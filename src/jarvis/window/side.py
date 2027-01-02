"""The left side of the window: what JARVIS is doing, and what it can be told at a click."""

import time
from collections.abc import Sequence

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..core.events import Errand, State
from ..voice.listener import Mode
from .look import AMBER, BLUE, CYAN, GREEN, RED
from .orb import Orb

_MODES = {
    Mode.OFF: ("オフ", "何も聞きません"),
    Mode.STANDBY: ("待機", "呼ばれるのを待ちます"),
    Mode.OPEN: ("会話", "そのまま話しかけられます"),
}
# What is shown while JARVIS works: the words, the colour, and how fast it turns.
_WORK = {
    State.THINKING: ("考えています", AMBER, 1.6),
    State.SEARCHING: ("調べています", GREEN, 1.6),
    State.EXECUTING: ("操作しています", BLUE, 1.2),
    State.GENERATING: ("答えています", CYAN, 1.2),
}
_LEVELS_EVERY = 33
# So many of the things that JARVIS works on are told here, one in each line.
_MOST_ERRANDS = 3
# What takes no longer is over before anybody has read it.
_WORTH_READING = 2.0


class Side(QWidget):
    quiet = Signal()
    halt = Signal()
    turned = Signal(object)
    wants_levels = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setFixedWidth(284)
        self.orb = Orb()
        self._state = QLabel()
        self._state.setProperty("kind", "state")
        self._state.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint = QLabel()
        self._hint.setProperty("kind", "dim")
        self._hint.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self._hint.setWordWrap(True)
        self._hint.setTextFormat(Qt.TextFormat.PlainText)
        self._hint.setMinimumHeight(58)

        self._modes = QButtonGroup(self)
        self._modes.setExclusive(True)
        modes = QHBoxLayout()
        modes.setSpacing(0)
        for mode, (text, tip) in _MODES.items():
            button = QPushButton(text)
            button.setCheckable(True)
            button.setProperty("kind", "part")
            button.setToolTip(tip)
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            button.clicked.connect(lambda checked, mode=mode: self.turned.emit(mode))
            self._modes.addButton(button, list(_MODES).index(mode))
            modes.addWidget(button)
        microphone = QLabel("マイク")
        microphone.setProperty("kind", "dim")

        self._quiet = QPushButton("黙る")
        self._quiet.setToolTip("話すのをやめます。作業は続けます（Esc）")
        self._quiet.clicked.connect(self.quiet)
        self._halt = QPushButton("止める")
        self._halt.setToolTip("話も作業も全部やめます（Shift+Esc）")
        self._halt.clicked.connect(self.halt)
        for button in (self._quiet, self._halt):
            # Whoever clicks here goes on typing where they were.
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        stops = QHBoxLayout()
        stops.addWidget(self._quiet)
        stops.addWidget(self._halt)

        column = QVBoxLayout(self)
        column.setContentsMargins(10, 10, 10, 14)
        column.setSpacing(8)
        column.addWidget(self.orb)
        column.addWidget(self._state)
        column.addWidget(self._hint)
        column.addStretch()
        self._more = QVBoxLayout()
        self._more.setSpacing(8)
        column.addLayout(self._more)
        column.addWidget(microphone)
        column.addLayout(modes)
        column.addSpacing(4)
        column.addLayout(stops)

        self._levels = QTimer(self)
        self._levels.setInterval(_LEVELS_EVERY)
        self._levels.timeout.connect(self.wants_levels)
        self._errands: Sequence[Errand] = ()
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._look_again)

        self.claps = True
        self._ready = False
        self._doing = State.IDLE
        self._talking = False
        self._mode: Mode | None = None
        self._passing = ""
        self.rest("")

    def put(self, part: QWidget) -> None:
        """Something else to be seen at a glance, or to be chosen"""
        self._more.addWidget(part)

    @property
    def talking(self) -> bool:
        return self._talking

    @property
    def ready(self) -> bool:
        """Whether JARVIS is there."""
        return self._ready

    def rest(self, why: str, *, trouble: bool = False) -> None:
        """JARVIS is not running."""
        self._ready = self._talking = False
        self._doing, self._mode, self._passing = State.IDLE, None, ""
        self.work_on(())
        self._show("止まっています", why, RED if trouble else BLUE, 0.1 if trouble else 0.0, lively=False)
        self._enable()

    def begin(self) -> None:
        """JARVIS is starting."""
        self.rest("")
        self._show("起動しています", "", BLUE, 1.6, lively=True)

    def is_ready(self) -> None:
        self._ready = True
        self._passing = ""
        self._look_again()

    def tell(self, passing: str) -> None:
        """Something that is going on for the moment; empty when it is over."""
        self._passing = passing
        if self._ready:
            self._look_again()
        else:
            self._hint.setText(passing)

    def work_on(self, errands: Sequence[Errand]) -> None:
        """What goes on in the background, whatever else JARVIS does."""
        self._errands = errands
        if errands:
            self._clock.start()
        else:
            self._clock.stop()
        self._look_again()

    def _told_errands(self) -> str:
        """Each in one line: what it is, and for how long it has been going on."""
        now = time.perf_counter()
        errands = [errand for errand in self._errands if now - errand.since >= _WORTH_READING]
        lines = []
        for errand in errands[: _MOST_ERRANDS if len(errands) <= _MOST_ERRANDS else _MOST_ERRANDS - 1]:
            how = f"  {now - errand.since:.0f}秒" if errand.doing is not State.IDLE else "  順番待ち"
            metrics = self._hint.fontMetrics()
            room = self._hint.width() - metrics.horizontalAdvance(how) - 4
            title = " ".join(errand.title.split())
            lines.append(metrics.elidedText(title, Qt.TextElideMode.ElideRight, room) + how)
        if len(errands) > _MOST_ERRANDS:
            lines.append(f"ほか{len(errands) - len(lines)}件")
        return "\n".join(lines)

    def become(self, state: State) -> None:
        self._doing = state
        self._look_again()

    def talk(self, now: bool) -> None:
        self._talking = now
        self._look_again()

    def turn(self, mode: Mode | None) -> None:
        """How the microphone is now; None if there is none."""
        self._mode = mode
        self._look_again()

    def hear(self, heard: float, said: float) -> None:
        """How loud it is, in dB."""
        self.orb.hear((said + 42) / 32 if self._talking else (heard + 58) / 42)

    def _look_again(self) -> None:
        if not self._ready:
            return
        hint = self._passing or self._told_errands()
        if self._talking:
            self._show("話しています", hint, CYAN, 0.7, lively=True)
        elif self._doing in _WORK:
            words, colour, pace = _WORK[self._doing]
            self._show(words, hint, colour, pace, lively=True)
        elif self._mode is Mode.OPEN:
            self._show("聞いています", hint or "そのまま話しかけてください。", CYAN, 0.35, lively=True)
        elif self._mode is Mode.STANDBY:
            how = "と呼ぶか、手を 2 回たたいてください。" if self.claps else "と呼んでください。"
            self._show("待機中", hint or f"「ジャービス」{how}", BLUE, 0.15, lively=False)
        elif self._mode is Mode.OFF:
            self._show("マイクはオフ", hint or "文字で話しかけられます。", BLUE, 0.05, lively=False)
        else:
            self._show("待機中", hint or "文字で話しかけてください。", BLUE, 0.15, lively=False)
        self._enable()

    def _show(self, state: str, hint: str, colour: str, pace: float, *, lively: bool) -> None:
        self._state.setText(state)
        self._hint.setText(hint)
        self.orb.become(colour, pace, lively=lively)
        listening = self._ready and (self._talking or self._mode is Mode.OPEN)
        if listening and not self._levels.isActive():
            self._levels.start()
        elif not listening:
            self._levels.stop()
            self.orb.hear(0)

    def _enable(self) -> None:
        busy = self._doing in _WORK
        self._quiet.setEnabled(self._ready and self._talking)
        self._halt.setEnabled(self._ready and (self._talking or busy))
        for number, mode in enumerate(_MODES):
            button = self._modes.button(number)
            button.setEnabled(self._ready and self._mode is not None)
            if self._mode is None:
                self._modes.setExclusive(False)
                button.setChecked(False)
                self._modes.setExclusive(True)
            elif self._mode is mode:
                button.setChecked(True)
