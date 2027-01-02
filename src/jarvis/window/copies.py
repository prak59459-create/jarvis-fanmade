"""The copies of what JARVIS keeps, in the window: to make one, to go back to one, and to move to another computer."""

import asyncio
from collections.abc import Callable
from datetime import datetime
from functools import partial
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import config as settings
from ..backup import copies
from ..backup.copies import Copy
from ..config import Config, ConfigError
from . import desktop
from .look import AMBER
from .parts import heading, words
from .worker import Job, Worker

_ABOUT = (
    "覚えたこと、会話、予約、記録、設定の控えを、毎日 1 つ作ります。記憶のファイルが壊れたら、いちばん新しい控えに、自動で戻します。"
    "API キーと、書類の中身は入りません。"
)
_ALSO = (
    "ほかのドライブにも置いておくと、ディスクが壊れても戻せます。控えには会話も入っています。"
    "OneDrive などのフォルダを選ぶと、その会社のサーバーにも送られます。"
)
_MOVE = "ほかのパソコンに移るときは、書き出したファイルを、移った先の JARVIS で読み込みます。"
_NOT_FROM_OTHERS = (
    "自分で書き出したファイルだけを読み込んでください。起動するプログラムや、予約した操作も入っています。"
)
_KEYS = (
    "API キー、家電や道具のキー、iPad のコードは入っていません。あとで入れ直してください。"
    "足した道具は、「道具を足す…」で使うようにするまで動きません。"
)
_KIND = "JARVIS の控え (*.zip)"


class Copying(QDialog):
    """The window does what is wanted here."""

    # How copies are made is set differently now.
    changed = Signal(object)
    # Everything is to be as it is in this copy: what JARVIS keeps, and the settings. For that, it has to end.
    wanted = Signal(object, bool, bool)

    def __init__(self, config: Config, worker: Worker, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("控えと引っ越し")
        self.setMinimumSize(660, 660)
        self._config = config
        self._worker = worker
        self._gone = False
        self._busy: Job | None = None
        self._there: list[Copy] = []

        self._daily = QCheckBox("毎日作る")
        self._daily.setChecked(config.backup.daily)
        self._daily.toggled.connect(lambda now: self._change({"backup.daily": now}))
        self._list = QTreeWidget()
        self._list.setHeaderLabels(["作った日時", "覚えていること", "予約", "大きさ"])
        self._list.setRootIsDecorated(False)
        self._list.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self._list.setAccessibleName("控え")
        self._list.itemSelectionChanged.connect(self._chosen)
        self._make = QPushButton("今すぐ作る")
        self._make.clicked.connect(lambda: self._do(copies.make, "作りました。", "作っています…"))
        self._back = QPushButton("この控えに戻す…")
        self._back.clicked.connect(lambda: self._ask(self._marked()[0]))
        self._drop = QPushButton("消す…")
        self._drop.clicked.connect(self._ask_to_drop)
        self._also = words()
        self._choose = QPushButton("選ぶ…")
        self._choose.clicked.connect(self._choose_also)
        self._not_also = QPushButton("やめる")
        self._not_also.clicked.connect(lambda: self._change({"backup.also": ""}))
        self._out = QPushButton("ファイルに書き出す…")
        self._out.clicked.connect(self._write_out)
        self._in = QPushButton("ファイルから読み込む…")
        self._in.clicked.connect(self._read_in)
        show = QPushButton("控えのフォルダを開く")
        show.clicked.connect(partial(desktop.open_file, "data/backup"))
        self._said = words(dim=True)
        close = QPushButton("閉じる")
        close.clicked.connect(self.reject)

        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 16)
        column.setSpacing(10)
        column.addWidget(words(_ABOUT))
        column.addWidget(self._daily)
        column.addWidget(self._list, 1)
        column.addLayout(_row(self._make, self._back, self._drop, None, show))
        column.addWidget(heading("ほかの場所にも置く"))
        column.addLayout(_row(self._also, self._choose, self._not_also))
        column.addWidget(words(_ALSO, dim=True))
        column.addWidget(heading("引っ越し"))
        column.addWidget(words(_MOVE, dim=True))
        column.addLayout(_row(self._out, self._in, None))
        column.addLayout(_row(self._said, close))
        self._show_also()
        self._look()

    def done(self, how: int) -> None:
        self._gone = True
        super().done(how)

    # What there is

    def _look(self) -> None:
        def over(job: Job) -> None:
            if self._gone:
                return
            self._there = job.result or []
            self._list.clear()
            for copy in self._there:
                about = (copy.called, f"{copy.notes} 件", f"{copy.rules} 件", copies.how_big(copy.size))
                line = QTreeWidgetItem(list(about))
                line.setData(0, Qt.ItemDataRole.UserRole, copy)
                self._list.addTopLevelItem(line)
            for number in range(self._list.columnCount() - 1):
                self._list.resizeColumnToContents(number)
                self._list.setColumnWidth(number, self._list.columnWidth(number) + 20)
            if newest := self._list.topLevelItem(0):
                self._list.setCurrentItem(newest)
            self._chosen()

        Job(self._worker, asyncio.to_thread(copies.there_are), over)

    def _marked(self) -> list[Copy]:
        return [line.data(0, Qt.ItemDataRole.UserRole) for line in self._list.selectedItems()]

    def _chosen(self) -> None:
        marked, free = len(self._marked()), self._busy is None
        self._back.setEnabled(marked == 1 and free)
        self._drop.setEnabled(marked > 0 and free)
        for button in (self._make, self._out, self._in):
            button.setEnabled(free)

    def _show_also(self) -> None:
        also = self._config.backup.also
        self._also.setText(also or "置きません。")
        self._not_also.setVisible(bool(also))

    # What the buttons do

    def _do(
        self,
        work: Callable[[], object],
        said: str,
        meanwhile: str = "",
        then: Callable[[], None] | None = None,
    ) -> None:
        """Has it done over there, because a disk may be slow. `then` comes after it if all went well."""
        self._said.setText(meanwhile)

        def over(job: Job) -> None:
            self._busy = None
            if self._gone:
                return
            self._said.setText(str(job.error) if job.error else said)
            if then and not job.error:
                then()
            self._look()

        self._busy = Job(self._worker, asyncio.to_thread(work), over)
        self._chosen()

    def _change(self, values: dict[str, object]) -> None:
        try:
            self._config = settings.change(values)
        except (ConfigError, OSError) as error:
            self._said.setText(str(error))
            return
        self._show_also()
        self.changed.emit(self._config)

    def _choose_also(self) -> None:
        if not (chosen := QFileDialog.getExistingDirectory(self, "控えを置くフォルダ")):
            return
        place = Path(chosen)

        def over() -> None:
            self._change({"backup.also": str(place)})

        self._do(partial(copies.begin_also, place), f"{place} にも置きます。", "置いています…", over)

    def _write_out(self) -> None:
        desk = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
        name = str(Path(desk) / f"JARVIS {datetime.now():%Y-%m-%d}.zip")
        file, _ = QFileDialog.getSaveFileName(self, "控えを書き出す", name, _KIND)
        if file:
            self._do(partial(copies.write_out, Path(file)), f"{file} に書き出しました。", "書き出しています…")

    def _read_in(self) -> None:
        file, _ = QFileDialog.getOpenFileName(self, "控えを読み込む", "", _KIND)
        if not file:
            return
        try:
            self._ask(copies.look_into(Path(file)))
        except copies.NoCopy as why:
            self._said.setText(str(why))

    def _ask(self, copy: Copy) -> None:
        question = Back(copy, self)
        question.accepted.connect(
            lambda: self.wanted.emit(copy, question.memory.isChecked(), question.setup.isChecked())
        )
        question.finished.connect(question.deleteLater)
        question.setModal(True)
        question.show()

    def _ask_to_drop(self) -> None:
        marked = self._marked()
        which = f"{marked[0].called} の控え" if len(marked) == 1 else f"{len(marked)} 個の控え"
        box = QMessageBox(self)
        box.setText(f"{which}を消しますか？ 元には戻せません。")
        yes = box.addButton("消す", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("やめる", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is yes:
            also = self._config.backup.also
            self._do(partial(copies.drop, marked, Path(also) if also else None), "消しました。")


class Back(QDialog):
    """Asks what of a copy is wanted back."""

    def __init__(self, copy: Copy, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        from_outside = copy.file.parent != copies.folder()
        self.setWindowTitle("控えを読み込む" if from_outside else "控えに戻す")
        self.setMinimumWidth(480)
        self.memory = QCheckBox(f"覚えたこと（{copy.notes} 件）・会話・予約（{copy.rules} 件）・記録")
        self.setup = QCheckBox("設定と、足した道具")
        for box, there, wished in (
            (self.memory, copy.has_memory, True),
            (self.setup, copy.has_setup, from_outside),
        ):
            box.setEnabled(there)
            box.setChecked(there and wished)
            box.toggled.connect(self._chosen)
        self._yes = QPushButton("読み込む" if from_outside else "戻す")
        self._yes.setProperty("kind", "main")
        self._yes.clicked.connect(self.accept)
        no = QPushButton("やめる")
        no.clicked.connect(self.reject)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 16)
        column.setSpacing(12)
        column.addWidget(
            words(
                f"{copy.called} の控えに戻します。JARVIS は起動し直します。"
                "今の状態も控えに残すので、あとで元に戻せます。"
            )
        )
        column.addWidget(self.memory)
        column.addWidget(self.setup)
        if from_outside:
            warning = words(_NOT_FROM_OTHERS)
            warning.setStyleSheet(f"color: {AMBER}")
            column.addWidget(warning)
        if not copy.is_from_here:
            column.addWidget(words(_KEYS, dim=True))
        column.addLayout(_row(None, self._yes, no))
        self._chosen()

    def _chosen(self) -> None:
        self._yes.setEnabled(self.memory.isChecked() or self.setup.isChecked())


def _row(*parts: QWidget | None) -> QHBoxLayout:
    """None: room in between. A text takes all the room there is."""
    row = QHBoxLayout()
    for part in parts:
        if part is None:
            row.addStretch()
        else:
            row.addWidget(part, 0 if isinstance(part, QPushButton) else 1)
    return row
