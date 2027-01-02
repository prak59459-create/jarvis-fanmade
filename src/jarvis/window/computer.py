"""How this computer is doing, in the window: its parts, its disks, its network, and what keeps it busy."""

from collections.abc import Sequence

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QHideEvent, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..pc.kinds import how_big
from ..pc.machine import Snapshot, how_long
from ..pc.state import Disk, Program
from .column import Column
from .look import AMBER
from .parts import heading, words

_EVERY = 2000
_PROGRAMS = 8
# So much room does it take to have four beside each other
_WIDE = 560


class ComputerPage(QWidget):
    # It is time to look again.
    wants_state = Signal()
    wants_network = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._waiting = words("パソコンの様子を見ています…", dim=True)
        self._worries = words()
        self._worries.setStyleSheet(f"color: {AMBER}")
        self._dials = {name: Dial(name) for name in ("CPU", "メモリ", "GPU", "GPU のメモリ", "バッテリー")}
        # Those of them that this computer has
        self._there = ["CPU", "メモリ"]
        self._places = QGridLayout()
        self._places.setSpacing(10)
        self._placed: object = None
        self._disks = Table(("ディスク", "", "空き"))
        self._programs = Table(("よく使っているアプリ", "CPU", "メモリ"))
        self._network = words("", dim=True)
        self._network.hide()
        self._ask = QPushButton("ネットワークを調べる")
        self._ask.setProperty("kind", "small")
        self._ask.clicked.connect(self._look_at_network)
        network = QVBoxLayout()
        network.setSpacing(6)
        network.addWidget(heading("ネットワーク"))
        network.addWidget(self._network)
        network.addWidget(self._ask, 0, Qt.AlignmentFlag.AlignLeft)

        self._all = QWidget()
        column = QVBoxLayout(self._all)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(16)
        column.addWidget(self._worries)
        column.addLayout(self._places)
        column.addWidget(self._disks)
        column.addLayout(network)
        column.addWidget(self._programs)
        self._list = Column(0, 0, 10, 8, spacing=10)
        self._list.put(self._waiting)
        self._list.put(self._all)
        self._all.hide()
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 8, 0, 0)
        whole.addWidget(self._list)
        # Nobody measures anything while nobody looks.
        self._timer = QTimer(self, interval=_EVERY)
        self._timer.timeout.connect(self.wants_state)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._timer.start()
        self.wants_state.emit()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._timer.stop()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self) -> None:
        """Those that are there go beside each other, as many as there is room for."""
        columns = 4 if self.width() >= _WIDE else 2
        if (self._there, columns) == self._placed:
            return
        self._placed = self._there, columns
        for dial in self._dials.values():
            self._places.removeWidget(dial)
        for number, name in enumerate(self._there):
            self._places.addWidget(self._dials[name], number // columns, number % columns)
        for name, dial in self._dials.items():
            # Only now: what stands nowhere would become a window of its own.
            dial.setVisible(name in self._there)
        for column in range(4):
            self._places.setColumnStretch(column, int(column < columns))

    def show_state(self, now: Snapshot | None) -> None:
        self._waiting.setVisible(now is None)
        self._all.setVisible(now is not None)
        if now is None:
            return
        load, gpu = now.load, now.load.gpu
        self._worries.setText("\n".join(now.worries))
        self._worries.setVisible(bool(now.worries))
        self._dials["CPU"].turn(load.cpu, f"起動から{how_long(now.running_for)}")
        self._dials["メモリ"].fill(load.memory, load.memory_total)
        there = ["CPU", "メモリ"]
        if gpu:
            there += ["GPU", "GPU のメモリ"]
            self._dials["GPU"].turn(gpu.percent, f"{gpu.temperature}℃")
            self._dials["GPU のメモリ"].fill(gpu.memory, gpu.memory_total)
        if now.battery:
            there.append("バッテリー")
            power = "電源につないでいます" if now.battery.plugged else "電源なしで動いています"
            self._dials["バッテリー"].turn(now.battery.percent, power)
        self._there = there
        self._arrange()
        self._disks.show_rows([_disk(disk) for disk in now.disks])
        self._programs.show_rows([_program(program) for program in now.programs[:_PROGRAMS]])

    def show_network(self, text: str) -> None:
        self._tell_of_network(text)
        self._ask.setText("もう一度調べる" if text else "ネットワークを調べる")
        self._ask.setEnabled(True)

    def _look_at_network(self) -> None:
        self._tell_of_network("調べています…")
        self._ask.setEnabled(False)
        self.wants_network.emit()

    def _tell_of_network(self, text: str) -> None:
        self._network.setText(text)
        self._network.setVisible(bool(text))


class Dial(QFrame):
    """How much of something is in use."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setProperty("kind", "tile")
        self.setAccessibleName(name)
        self._number = QLabel("–")
        self._number.setProperty("kind", "title")
        self._bar = _bar()
        self._about = QLabel()
        self._about.setProperty("kind", "dim")
        self._about.setWordWrap(True)
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 10, 12, 10)
        column.setSpacing(6)
        for part in (heading(name), self._number, self._bar, self._about):
            column.addWidget(part)
        column.addStretch()

    def turn(self, percent: float, about: str) -> None:
        self._number.setText(f"{percent:.0f}%")
        self._bar.setValue(round(percent))
        self._about.setText(about)

    def fill(self, used: int, total: int) -> None:
        """In MiB"""
        self.turn(100 * used / max(total, 1), f"{used / 1024:.1f} / {total / 1024:.0f} GB")


class Table(QWidget):
    """A few rows below a title. The first of three columns takes the room that there is."""

    def __init__(self, head: tuple[str, str, str]) -> None:
        super().__init__()
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(18)
        self._grid.setVerticalSpacing(6)
        self._grid.setColumnStretch(0, 1)
        for at, text in enumerate(head):
            self._grid.addWidget(heading(text), 0, at, _side(at))
        self._rows: list[tuple[QLabel, QLabel | QProgressBar, QLabel]] = []

    def show_rows(self, rows: Sequence[tuple[str, str | int, str]]) -> None:
        """A number in the middle is shown as a bar, in percent."""
        while len(self._rows) > len(rows):
            for part in self._rows.pop():
                part.deleteLater()
        for number, (name, middle, last) in enumerate(rows):
            if number == len(self._rows):
                self._add(isinstance(middle, int))
            first, second, third = self._rows[number]
            first.setText(name)
            third.setText(last)
            if isinstance(second, QProgressBar) and isinstance(middle, int):
                second.setValue(middle)
            elif isinstance(second, QLabel):
                second.setText(str(middle))

    def _add(self, bar: bool) -> None:
        first, last = QLabel(), QLabel()
        first.setTextFormat(Qt.TextFormat.PlainText)
        middle: QLabel | QProgressBar = _bar() if bar else QLabel()
        if isinstance(middle, QProgressBar):
            middle.setFixedWidth(120)
        row = (first, middle, last)
        for at, part in enumerate(row):
            side = Qt.AlignmentFlag.AlignVCenter if part is middle and bar else _side(at)
            self._grid.addWidget(part, len(self._rows) + 1, at, side)
        self._rows.append(row)


def _bar() -> QProgressBar:
    bar = QProgressBar()
    bar.setRange(0, 100)
    bar.setTextVisible(False)
    return bar


def _side(column: int) -> Qt.AlignmentFlag:
    return Qt.AlignmentFlag.AlignRight if column else Qt.AlignmentFlag.AlignLeft


def _disk(disk: Disk) -> tuple[str, int, str]:
    used = round(100 * (1 - disk.free / max(disk.total, 1)))
    return disk.name, used, f"{how_big(disk.free)} / {how_big(disk.total)}"


def _program(program: Program) -> tuple[str, str, str]:
    return program.name, f"{program.cpu:.0f}%", how_big(program.memory)
