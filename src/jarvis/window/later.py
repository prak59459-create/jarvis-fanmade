"""What JARVIS does by itself, in the window: timers, alarms and whatever waits for its time, and when it speaks up."""

import time
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import days
from ..routines.rules import Kind
from ..routines.talk import NAMES
from ..routines.times import length
from ..routines.view import NOTHING
from .column import Column
from .look import AMBER, DIM
from .parts import empty, heading, small_button, words

_EXAMPLE = "例: 平日の7時に起こして"
_EMPTY = (
    "予約はありません。上に書くか、いつでも話しかけてください。\n\n"
    "・10分後に教えて\n・毎晩11時に、薬を飲むように言って\n・日の入りに電気をつけて\n・玄関のドアが開いたら教えて"
)
_TITLES = ("これから", "そうなったら", "止めているもの")
_SPEAKS = "気づいたことがあれば、自分から話しかけます。"
# The left of each: when it is due, or how long there is left
_WIDTH = 104


class LaterPage(QWidget):
    # What the user has written, such as 「平日の7時に起こして」
    wanted = Signal(str)
    # By number: it is not wanted any more; or it is to be at rest, or to go on.
    dropped = Signal(int)
    paused = Signal(int, bool)
    # Whether JARVIS is to be silent for the rest of the day, unless it is asked
    hushed = Signal(bool)
    # What the user did not want to hear of may be told again.
    allowed_again = Signal(str)
    wants_settings = Signal()

    def __init__(self, now: Callable[[], float] = time.time) -> None:
        super().__init__()
        self._now = now
        self._shown: object = None
        self._tiles: list[Tile] = []
        self._entry = QLineEdit()
        self._entry.setPlaceholderText(_EXAMPLE)
        self._entry.setAccessibleName("予約すること")
        self._entry.returnPressed.connect(self._want)
        self._add = QPushButton("予約する")
        self._add.setProperty("kind", "main")
        self._add.clicked.connect(self._want)
        entry = QHBoxLayout()
        entry.addWidget(self._entry, 1)
        entry.addWidget(self._add)
        self._said = words()
        self._said.hide()

        self._rules = QWidget()
        self._column = QVBoxLayout(self._rules)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(8)
        self._speaks = Speaks()
        self._speaks.hushed.connect(self.hushed)
        self._speaks.allowed_again.connect(self.allowed_again)
        self._speaks.wants_settings.connect(self.wants_settings)
        self._list = Column(0, 0, 10, 8, spacing=18)
        self._list.put(self._rules)
        self._list.put(self._speaks)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 8, 0, 0)
        column.setSpacing(8)
        column.addLayout(entry)
        column.addWidget(self._said)
        column.addWidget(self._list, 1)

        # Nobody counts down while nobody looks.
        self._clock = QTimer(self, interval=250)
        self._clock.timeout.connect(self._tick)
        self.show_rules(NOTHING)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._clock.start()
        self._tick()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._clock.stop()

    def wake(self, now: bool) -> None:
        """Whether JARVIS is there to keep any of it."""
        for part in (self._entry, self._add):
            part.setEnabled(now)
        self._speaks.setVisible(now)
        if not now:
            self.show_rules(NOTHING)
            self._said.hide()

    def show_rules(self, told: Mapping[str, Any]) -> None:
        rules = told["rules"]
        if rules == self._shown:
            return
        self._shown = rules
        at = self._list.verticalScrollBar().value()
        empty(self._column)
        self._tiles = []
        if not rules:
            self._put(words(_EMPTY, dim=True))
        by_clock = [rule for rule in rules if rule["active"] and rule["due"] is not None]
        if_so = [rule for rule in rules if rule["active"] and rule["due"] is None]
        at_rest = [rule for rule in rules if not rule["active"]]
        for title, those in zip(_TITLES, (by_clock, if_so, at_rest), strict=True):
            if those:
                self._put(heading(title))
            for rule in those:
                tile = Tile(rule)
                tile.dropped.connect(self.dropped)
                tile.paused.connect(self.paused)
                self._tiles.append(tile)
                self._put(tile)
        self._tick()
        self._list.settle()
        self._list.verticalScrollBar().setValue(at)

    def _put(self, part: QWidget) -> None:
        self._column.addWidget(part)
        part.show()

    def show_suggest(self, told: Mapping[str, Any]) -> None:
        self._speaks.show_state(told, self._now())

    def answer(self, said: str, *, understood: bool) -> None:
        """What has become of that which the user has written."""
        self._add.setEnabled(True)
        self._said.setText(said)
        self._said.setStyleSheet("" if understood else f"color: {AMBER}")
        self._said.show()
        if understood:
            self._entry.clear()

    def _want(self) -> None:
        # One thing after the other
        if self._add.isEnabled() and (text := self._entry.text().strip()):
            self._add.setEnabled(False)
            self.wanted.emit(text)

    def _tick(self) -> None:
        for tile in self._tiles:
            tile.tick(self._now())


class Tile(QFrame):
    """One thing that is to be done: when, what, and what the user can do about it."""

    dropped = Signal(int)
    paused = Signal(int, bool)

    def __init__(self, rule: Mapping[str, Any]) -> None:
        super().__init__()
        self.setProperty("kind", "tile")
        self._rule = rule
        kind, active = Kind(rule["kind"]), bool(rule["active"])
        self._counts_down = kind is Kind.TIMER and rule["due"] is not None
        self._at = QLabel()
        self._at.setProperty("kind", "title")
        self._at.setFixedWidth(_WIDTH)
        self._left = QLabel()
        self._left.setProperty("kind", "dim")
        self._bar = QProgressBar()
        self._bar.setRange(0, 1000)
        self._bar.setTextVisible(False)
        self._bar.setFixedWidth(_WIDTH - 12)
        if not self._counts_down:
            self._bar.hide()
        clock = QVBoxLayout()
        clock.setSpacing(2)
        for part in (self._at, self._bar, self._left):
            clock.addWidget(part)
        clock.addStretch()

        name = heading(NAMES[kind])
        what = words(rule["what"])
        when = words(rule["when"], dim=True)
        if not active:
            what.setStyleSheet(f"color: {DIM}")
        about = QVBoxLayout()
        about.setSpacing(2)
        about.addWidget(name)
        if rule["what"] != NAMES[kind]:
            about.addWidget(what)
        if rule["when"]:
            about.addWidget(when)
        about.addStretch()

        row = QHBoxLayout(self)
        row.setContentsMargins(14, 10, 10, 10)
        row.setSpacing(12)
        row.addLayout(clock)
        row.addLayout(about, 1)
        if rule["pauses"]:
            self.active = QCheckBox("使う")
            self.active.setChecked(active)
            self.active.setAccessibleName(f"{rule['what']}を使う")
            self.active.setToolTip("外すと、また付けるまで何もしません")
            self.active.clicked.connect(lambda checked: self.paused.emit(rule["id"], not checked))
            row.addWidget(self.active)
        away = small_button("消す", f"{rule['what']}を消す")
        away.clicked.connect(lambda: self.dropped.emit(rule["id"]))
        row.addWidget(away)

    def tick(self, now: float) -> None:
        """It is so late now, in seconds since 1970."""
        due = self._rule["due"]
        if due is None:
            # It waits for something, or it is at rest.
            self._at.setText("もし" if self._rule["active"] else "–")
            self._left.hide()
            return
        left = max(0.0, due - now)
        if self._counts_down:
            self._at.setText(countdown(left))
            self._bar.setValue(round(1000 * left / max(self._rule["length"], left, 1)))
            self._left.hide()
            return
        at, today = datetime.fromtimestamp(due), datetime.fromtimestamp(now).date()
        self._at.setText(f"{at.hour}:{at.minute:02}")
        self._left.setText(_day(at.date(), today) if at.date() != today else f"あと{_about(left)}")


class Speaks(QWidget):
    """Whether JARVIS speaks without having been asked, and what it is not to speak of."""

    hushed = Signal(bool)
    allowed_again = Signal(str)
    wants_settings = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._quiet = False
        self._state = words(_SPEAKS)
        self._turn = small_button("")
        self._turn.clicked.connect(lambda: self.hushed.emit(not self._quiet))
        settings = small_button("話題と時間を選ぶ…")
        settings.clicked.connect(self.wants_settings)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        for button in (self._turn, settings):
            buttons.addWidget(button)
        buttons.addStretch()
        self._refused = QWidget()
        self._rows = QVBoxLayout(self._refused)
        self._rows.setContentsMargins(0, 6, 0, 0)
        self._rows.setSpacing(4)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addWidget(heading("自分から話しかけること"))
        column.addWidget(self._state)
        column.addLayout(buttons)
        column.addWidget(self._refused)
        self.show_state({"quiet": False, "until": None, "refused": []}, 0.0)

    def show_state(self, told: Mapping[str, Any], now: float) -> None:
        self._quiet = bool(told["quiet"])
        until = told["until"]
        if not self._quiet:
            self._state.setText(_SPEAKS)
        elif until is None:
            self._state.setText("自分からは話しかけません。")
        else:
            at, today = datetime.fromtimestamp(until), datetime.fromtimestamp(now).date()
            self._state.setText(
                f"{days.called(at.date(), today)}の{days.clock(at)}まで、自分からは話しかけません。"
            )
        self._turn.setText("話しかけてよい" if self._quiet else "今日は話しかけない")
        self._show_refused(told["refused"])

    def _show_refused(self, refused: Sequence[Mapping[str, str]]) -> None:
        empty(self._rows)
        self._refused.setVisible(bool(refused))
        if refused:
            self._rows.addWidget(words("もう知らせないこと", dim=True))
        for one in refused:
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            again = small_button("また知らせる", f"「{one['text']}」を、また知らせる")
            again.clicked.connect(lambda _=False, about=one["about"]: self.allowed_again.emit(about))
            row.addWidget(words(one["text"]), 1)
            row.addWidget(again, 0, Qt.AlignmentFlag.AlignTop)
            self._rows.addWidget(line)


def countdown(seconds: float) -> str:
    """「4:07」, 「1:04:07」. It says 0:01 until the last moment, and 0:00 when it is over."""
    whole = int(-(-seconds // 1))
    hours, rest = divmod(whole, 3600)
    minutes, left = divmod(rest, 60)
    return f"{hours}:{minutes:02}:{left:02}" if hours else f"{minutes}:{left:02}"


def _about(seconds: float) -> str:
    """As exactly as anybody wants to know it: 「8時間12分」, 「45秒」"""
    return length(seconds // 60 * 60 if seconds >= 60 else max(1, seconds))


def _day(day: date, today: date) -> str:
    weekday = f"（{days.WEEKDAYS[day.weekday()]}）"
    word = {1: "明日", 2: "明後日"}.get((day - today).days)
    return f"{word or f'{day.month}月{day.day}日'}{weekday}"
