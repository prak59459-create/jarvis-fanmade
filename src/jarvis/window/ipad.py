"""How an iPad is connected: a QR code for its camera, and whether it is there."""

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any

import segno
from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import config as settings
from .. import firewall
from ..config import Config, ConfigError
from ..ipad import pairing
from ..keys import KeyStoreError
from . import markup
from .look import AMBER, GREEN
from .worker import Job

GUIDE = "https://github.com/prak59459-create/jarvis-fanmade#ipad-の画面"

_ABOUT = (
    "iPad に、JARVIS がしていること、会話、天気、パソコンの様子を出します。"
    "iPad に話しかけたり、文字を送ったりもできます。"
    "iPad とこのパソコンは、同じ Wi-Fi につながっている必要があります。"
)
_FIRST = "初めてのときは、Windows が「このアプリがデバイスに変更を加えることを許可しますか？」と聞きます。「はい」を選んでください。"
_STEPS = (
    f"1. iPad に JARVIS のアプリを入れます（{markup.link(GUIDE, '入れ方')}）。",
    "2. iPad の「カメラ」でこの QR コードを写し、出てきたボタンを押します。",
    "3. iPad が「ローカルネットワーク上のデバイスの検索」の許可を求めたら、「許可」を押します。",
)
_IF_NOT = (
    "つながらないときは、iPad とパソコンが同じ Wi-Fi にいるか確かめてください。"
    "ゲスト用の Wi-Fi では、つながらないことがあります。"
)


class Pairing(QDialog):
    """Shows how an iPad gets in. The window does what is wanted here."""

    # The iPad is let in from now on, or no longer, or with another code.
    changed = Signal(object)

    def __init__(
        self,
        config: Config,
        run: Callable[[Coroutine[Any, Any, Any], Callable[[Job], None]], Job],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("iPad をつなぐ")
        self.setMinimumSize(660, 470)
        self._config = config
        self._run = run
        self._gone = False

        self._begin = QPushButton("つなげるようにする")
        self._begin.setProperty("kind", "main")
        self._begin.clicked.connect(self._switch_on)
        self._said = _words("")
        self._picture = Picture()
        # What to type without a camera. In one piece, however narrow it is here.
        self._typed = QLabel()
        self._typed.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._there = QLabel()
        self._there.setProperty("kind", "state")
        self._hint = _words(_IF_NOT)
        self._allow = QPushButton("ファイアウォールで許可する…")
        self._allow.clicked.connect(lambda: self._open_firewall())

        self._pages = QStackedWidget()
        for page in (self._first_page(), self._code_page()):
            self._pages.addWidget(page)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 16)
        column.addWidget(self._pages, 1)
        column.addWidget(self._said)
        self.show_ipads(0)
        self._show()

    def show_ipads(self, count: int) -> None:
        """How many iPads are connected just now."""
        there = "つながっています" if count == 1 else f"{count} 台つながっています"
        self._there.setText(f"● iPad が{there}" if count else "○ iPad を待っています…")
        self._there.setStyleSheet(f"color: {GREEN if count else AMBER}")
        self._hint.setVisible(not count)

    def done(self, how: int) -> None:
        self._gone = True
        super().done(how)

    # The two pages

    def _first_page(self) -> QWidget:
        page, column = _page()
        title = QLabel("iPad をつなぐ")
        title.setProperty("kind", "title")
        column.addWidget(title)
        column.addWidget(_words(_ABOUT))
        column.addWidget(_words(_FIRST))
        column.addStretch()
        column.addLayout(self._row(self._begin))
        return page

    def _code_page(self) -> QWidget:
        page, column = _page()
        steps = _words("<br>".join(_STEPS), plain=False)
        steps.setOpenExternalLinks(True)
        column.addWidget(self._there)
        column.addWidget(steps)
        beside = QHBoxLayout()
        beside.setSpacing(18)
        beside.addWidget(self._picture)
        right = QVBoxLayout()
        right.setSpacing(10)
        right.addWidget(_words("カメラを使えないときは、アプリに次の 2 つを入力します。"))
        right.addWidget(self._typed)
        right.addStretch()
        right.addWidget(self._hint)
        right.addWidget(self._allow, 0, Qt.AlignmentFlag.AlignLeft)
        beside.addLayout(right, 1)
        column.addLayout(beside)
        column.addStretch()
        again, off = QPushButton("コードを作り直す"), QPushButton("つながないようにする")
        again.setToolTip("前のコードでつないだ iPad は、つながらなくなります")
        again.clicked.connect(self._change_code)
        off.clicked.connect(self._switch_off)
        column.addLayout(self._row(again, off))
        return page

    def _row(self, *buttons: QPushButton) -> QHBoxLayout:
        close = QPushButton("閉じる")
        close.clicked.connect(self.reject)
        row = QHBoxLayout()
        for button in buttons:
            row.addWidget(button)
        row.addStretch()
        row.addWidget(close)
        return row

    def _show(self) -> None:
        ipad = self._config.ipad
        self._pages.setCurrentIndex(int(ipad.use))
        if not ipad.use:
            return
        try:
            invitation = pairing.invitation(ipad.port)
        except KeyStoreError as error:
            self._said.setText(str(error))
            return
        self._picture.show_link(invitation.link)
        self._typed.setText(f"アドレス: {invitation.addresses[0]}\nコード: {invitation.readable_code}")
        self._allow.hide()
        self._do(
            asyncio.to_thread(firewall.is_open, ipad.port),
            lambda job: self._allow.setVisible(job.result is False),
        )

    # What the buttons do

    def _switch_on(self) -> None:
        self._begin.setEnabled(False)
        self._open_firewall(then=lambda: self._change(True))

    def _switch_off(self) -> None:
        self._begin.setEnabled(True)
        self._change(False)

    def _change(self, use: bool) -> None:
        try:
            self._config = settings.change({"ipad.use": use})
        except (ConfigError, OSError) as error:
            self._said.setText(str(error))
            self._begin.setEnabled(True)
            return
        self._show()
        self.changed.emit(self._config)

    def _change_code(self) -> None:
        try:
            pairing.new_code()
        except KeyStoreError as error:
            self._said.setText(str(error))
            return
        self._said.setText("新しいコードにしました。iPad でもう一度、QR コードを写してください。")
        self._show()
        self.changed.emit(self._config)

    def _open_firewall(self, then: Callable[[], None] = lambda: None) -> None:
        """Even without it the iPad may come in: there may be another firewall, or none."""
        port = self._config.ipad.port
        self._said.setText("Windows の確認が出たら、「はい」を選んでください…")
        self._allow.setEnabled(False)

        def over(job: Job) -> None:
            self._allow.setEnabled(True)
            self._said.setText(str(job.error or ""))
            self._allow.setVisible(job.error is not None)
            then()

        async def work() -> None:
            if not await asyncio.to_thread(firewall.is_open, port):
                await asyncio.to_thread(firewall.open_up, port)

        self._do(work(), over)

    def _do(self, work: Coroutine[Any, Any, Any], then: Callable[[Job], None]) -> None:
        self._run(work, lambda job: None if self._gone else then(job))


class Picture(QWidget):
    """A QR code. It is painted, so that it is sharp at every scale of the screen."""

    _SIZE = 236
    # Cameras need this much white around it.
    _EDGE = 4

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(QSize(self._SIZE, self._SIZE))
        self.setAccessibleName("iPad のカメラで写す QR コード")
        self._rows: tuple[tuple[int, ...], ...] = ()

    def show_link(self, link: str) -> None:
        self._rows = tuple(tuple(row) for row in segno.make(link, error="m", micro=False).matrix)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        if not self._rows:
            return
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("white"))
        # Whole points, or else there would be lines between the squares.
        size = self._SIZE // (len(self._rows) + 2 * self._EDGE)
        begin = (self._SIZE - size * len(self._rows)) / 2
        for y, row in enumerate(self._rows):
            for x, dark in enumerate(row):
                if dark:
                    painter.fillRect(QRectF(begin + x * size, begin + y * size, size, size), QColor("black"))


def _page() -> tuple[QWidget, QVBoxLayout]:
    page = QWidget()
    column = QVBoxLayout(page)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(12)
    return page, column


def _words(text: str, *, plain: bool = True) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText if plain else Qt.TextFormat.RichText)
    return label
