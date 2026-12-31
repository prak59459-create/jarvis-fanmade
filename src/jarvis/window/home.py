"""The home in the window: every room with what is in it, and what a click does to it."""

import time
from collections.abc import Mapping
from functools import partial
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QResizeEvent, QWheelEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .column import Column

# What a click will do, in one word
_VERBS = {
    "on": "つける",
    "off": "消す",
    "open": "開ける",
    "close": "閉める",
    "lock": "施錠",
    "unlock": "解錠",
    "clean": "掃除",
    "return_to_base": "戻す",
}
# Where 「つける」 is not what one says
_OTHER_VERBS = {
    ("vacuum", "on"): "掃除",
    ("plug", "on"): "入れる",
    ("plug", "off"): "切る",
    ("fan", "on"): "回す",
    ("fan", "off"): "止める",
}
_TILE = 218
# What comes in while somebody is at a slider would pull it out of their hand.
_HANDS_OFF = 2.0
_MISSING = {
    "connecting": "Home Assistant とつないでいます…",
    "unreachable": "Home Assistant につながりません。動いているか確認してください。つながるまで、何度でも試します。",
    "refused": "Home Assistant に入れません。もう一度つないでください。",
}
_NOT_YET = (
    "家電は、まだつながっていません。\n\n"
    "Home Assistant（家電をまとめる無料のソフト）とつなぐと、照明・エアコン・カーテン・テレビ・鍵などを、"
    "声でもここからでも操作できます。"
)
_EMPTY = "JARVIS に使わせる家電が、まだ選ばれていません。"


class HomePage(QWidget):
    # What was clicked: which thing, what to do with it, with which value, and whether the user is sure.
    touched = Signal(str, str, object, bool)
    # The user wants to connect the home, or to choose what JARVIS may use.
    wants_setup = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._told: Mapping[str, Any] | None = None
        self._built: object = None
        self._tiles: dict[str, Tile] = {}
        self._rooms: list[Room] = []
        self._words = QLabel()
        self._words.setWordWrap(True)
        self._words.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._begin = QPushButton("家電をつなぐ…")
        self._begin.setProperty("kind", "main")
        self._begin.clicked.connect(self.wants_setup)
        self._list = Column(0, 0, 10, 8, spacing=10)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 4, 0, 0)
        column.setSpacing(12)
        column.addWidget(self._words)
        column.addWidget(self._begin, 0, Qt.AlignmentFlag.AlignLeft)
        column.addWidget(self._list, 1)
        self.show_home(None)

    def show_home(self, told: Mapping[str, Any] | None) -> None:
        self._told = told
        status = told["status"] if told else ""
        things = bool(told and (told["rooms"] or told["scenes"]))
        words = _NOT_YET if not told else _MISSING.get(status, "" if things else _EMPTY)
        self._words.setText(words)
        self._words.setVisible(bool(words))
        self._begin.setText("使う家電を選ぶ…" if told and status == "online" else "家電をつなぐ…")
        self._begin.setVisible(bool(words) and status not in ("connecting", "unreachable"))
        self._list.setVisible(things and status == "online")
        if told and things:
            self._show_things(told)

    def _show_things(self, told: Mapping[str, Any]) -> None:
        # Only what is there decides about the places; how it is changes all the time.
        there = (
            [(scene["id"], scene["name"]) for scene in told["scenes"]],
            [
                (
                    room["name"],
                    [(t["id"], t["name"], t["kind"], "level" in t, "modes" in t) for t in room["things"]],
                )
                for room in told["rooms"]
            ],
        )
        if there != self._built:
            self._built = there
            self._build(told)
        for room, shown in zip(told["rooms"], self._rooms, strict=True):
            shown.about.setText(room["about"])
            for thing in room["things"]:
                self._tiles[thing["id"]].show_thing(thing)

    def _build(self, told: Mapping[str, Any]) -> None:
        self._list.clear()
        self._tiles, self._rooms = {}, []
        if told["scenes"]:
            scenes = Room("シーン")
            for scene in told["scenes"]:
                button = QPushButton(scene["name"])
                button.clicked.connect(
                    lambda _=False, s=scene: self.touched.emit(s["id"], s["action"], None, False)
                )
                scenes.add(button)
            self._list.put(scenes)
        for room in told["rooms"]:
            shown = Room(room["name"])
            for thing in room["things"]:
                tile = self._tiles[thing["id"]] = Tile(thing)
                tile.touched.connect(self.touched)
                shown.add(tile)
            self._rooms.append(shown)
            self._list.put(shown)


class Room(QWidget):
    """Its name, and what is in it, side by side for as long as there is room."""

    def __init__(self, name: str) -> None:
        super().__init__()
        title = QLabel(name)
        title.setProperty("kind", "name")
        self.about = QLabel()
        self.about.setProperty("kind", "dim")
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(title)
        head.addWidget(self.about)
        head.addStretch()
        self._grid = QGridLayout()
        self._grid.setSpacing(8)
        self._things: list[QWidget] = []
        self._columns = 0
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addLayout(head)
        column.addLayout(self._grid)

    def add(self, thing: QWidget) -> None:
        self._things.append(thing)
        self._columns = 0

    def resizeEvent(self, event: QResizeEvent) -> None:
        columns = max(1, (event.size().width() + self._grid.spacing()) // (_TILE + self._grid.spacing()))
        if columns != self._columns:
            for number in range(max(columns, self._columns)):
                self._grid.setColumnStretch(number, int(number < columns))
            self._columns = columns
            for number, thing in enumerate(self._things):
                self._grid.addWidget(thing, number // columns, number % columns, Qt.AlignmentFlag.AlignTop)
        super().resizeEvent(event)


class Tile(QFrame):
    """One thing: how it is, and what can be done with it."""

    touched = Signal(str, str, object, bool)

    def __init__(self, thing: Mapping[str, Any]) -> None:
        super().__init__()
        self.setProperty("kind", "tile")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._thing = thing
        self._held = 0.0
        self._name = QLabel(thing["name"])
        self._name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._name.setToolTip(thing["name"])
        self._text = QLabel()
        self._text.setProperty("kind", "dim")
        self._text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._tap = QPushButton()
        self._tap.setProperty("kind", "small")
        self._tap.clicked.connect(self._tapped)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addWidget(self._name)
        words.addWidget(self._text)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addLayout(words, 1)
        head.addWidget(self._tap, 0, Qt.AlignmentFlag.AlignVCenter)
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(12, 8, 10, 8)
        self._column.setSpacing(6)
        self._column.addLayout(head)
        self._level: Slider | Steps | None = None
        self._modes: QComboBox | None = None
        if "modes" in thing:
            self._modes = _Modes()
            self._modes.setAccessibleName(f"{thing['name']}の運転")
            self._modes.addItems(thing["modes"]["choices"])
            self._modes.activated.connect(self._mode_chosen)
            self._column.addWidget(self._modes)
        if level := thing.get("level"):
            self._level = (Steps if level["unit"] == "°" else Slider)(thing["name"], level["name"])
            self._level.chosen.connect(self._level_chosen)
            self._column.addWidget(self._level)

    def show_thing(self, thing: Mapping[str, Any]) -> None:
        self._thing = thing
        self._text.setText(thing["text"])
        self._text.setToolTip(thing["text"])
        if self.property("on") != bool(thing["on"]):
            self.setProperty("on", bool(thing["on"]))
            # Only then the style sheet takes notice of it.
            self.style().polish(self)
        tap = thing["tap"]
        self._tap.setVisible(tap is not None)
        if tap:
            verb = _OTHER_VERBS.get((thing["kind"], tap), _VERBS.get(tap, tap))
            self._tap.setText(verb)
            self._tap.setAccessibleName(f"{thing['name']}を{verb}")
        if self._level:
            level = thing.get("level")
            self._level.setEnabled(level is not None)
            if level and time.monotonic() - self._held > _HANDS_OFF:
                self._level.show_level(level)
        if self._modes and "modes" in thing and not self._modes.view().isVisible():
            self._modes.setCurrentIndex(self._modes.findText(thing["modes"]["value"]))

    def _tapped(self) -> None:
        if self._thing["asks"]:
            box = QMessageBox(self)
            box.setText(f"{self._thing['name']}を開けますか？")
            yes = box.addButton("開ける", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("やめる", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is not yes:
                return
        self.touched.emit(self._thing["id"], self._thing["tap"], None, self._thing["asks"])

    def _level_chosen(self, value: float) -> None:
        self._held = time.monotonic()
        self.touched.emit(self._thing["id"], self._thing["level"]["action"], value, False)

    def _mode_chosen(self, index: int) -> None:
        if self._modes:
            mode = self._modes.itemText(index)
            self.touched.emit(self._thing["id"], self._thing["modes"]["action"], mode, False)


class _Modes(QComboBox):
    """It is the page that moves when the wheel is turned here."""

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()


class _Bar(QSlider):
    def wheelEvent(self, event: QWheelEvent) -> None:
        # Otherwise the light would change whenever somebody looks for something further down.
        event.ignore()


class Slider(QWidget):
    """For what goes from 0 to 100."""

    chosen = Signal(float)

    def __init__(self, name: str, what: str) -> None:
        super().__init__()
        self._bar = _Bar(Qt.Orientation.Horizontal)
        self._bar.setAccessibleName(f"{name}の{what}")
        self._bar.setRange(0, 100)
        self._bar.setPageStep(10)
        label = QLabel(what)
        label.setProperty("kind", "tiny")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(label)
        row.addWidget(self._bar, 1)
        # Somebody who is on the way to the right value passes many others.
        self._settled = QTimer(self)
        self._settled.setSingleShot(True)
        self._settled.setInterval(250)
        self._settled.timeout.connect(lambda: self.chosen.emit(float(self._bar.value())))
        self._bar.valueChanged.connect(self._moved)
        self._bar.sliderReleased.connect(self._settled.start)

    def show_level(self, level: Mapping[str, Any]) -> None:
        if self._bar.isSliderDown() or self._settled.isActive():
            return
        # What is only shown is nothing that somebody wants.
        self._bar.blockSignals(True)
        self._bar.setRange(round(level["low"]), round(level["high"]))
        self._bar.setValue(round(level["value"] or 0))
        self._bar.blockSignals(False)

    def _moved(self) -> None:
        if not self._bar.isSliderDown():
            self._settled.start()


class Steps(QWidget):
    """For a temperature: a little more, a little less."""

    chosen = Signal(float)

    def __init__(self, name: str, what: str) -> None:
        super().__init__()
        self._level: Mapping[str, Any] = {}
        self._value = QLabel()
        self._value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._less, self._more = QPushButton("−"), QPushButton("＋")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        for button, way, word in ((self._less, -1, "下げる"), (self._more, 1, "上げる")):
            button.setProperty("kind", "small")
            button.setAccessibleName(f"{name}の{what}を{word}")
            button.clicked.connect(partial(self._step, way))
        row.addWidget(self._less)
        row.addWidget(self._value, 1)
        row.addWidget(self._more)
        self._wanted: float | None = None
        self._settled = QTimer(self)
        self._settled.setSingleShot(True)
        self._settled.setInterval(600)
        self._settled.timeout.connect(self._choose)

    def show_level(self, level: Mapping[str, Any]) -> None:
        if self._settled.isActive():
            return
        self._level, self._wanted = level, level["value"]
        self._tell()

    def _step(self, way: int, _: bool = False) -> None:
        if not self._level:
            return
        now = self._wanted if self._wanted is not None else (self._level["low"] + self._level["high"]) / 2
        self._wanted = min(max(now + way * self._level["step"], self._level["low"]), self._level["high"])
        self._tell()
        self._settled.start()

    def _choose(self) -> None:
        if self._wanted is not None:
            self.chosen.emit(self._wanted)

    def _tell(self) -> None:
        self._value.setText("—" if self._wanted is None else f"{self._wanted:g}°")
