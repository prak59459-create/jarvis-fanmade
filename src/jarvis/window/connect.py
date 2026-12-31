"""How the home is connected: Home Assistant is found or made, and the user says what JARVIS may use."""

from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import config as settings
from .. import keys
from ..config import Config, ConfigError
from ..home import machine, sign_in
from ..home.link import visit
from . import markup
from .report import Report, Telling
from .worker import Job, Worker

GUIDE = "https://github.com/prak59459-create/jarvis-fanmade#家電をつなぐ"

_ABOUT = (
    "Home Assistant は、いろいろなメーカーの家電をまとめて動かす、無料のソフトです。"
    "JARVIS は、これを通して家電を操作します。"
)
_FIRST = "「つなぐ」を押すと、ブラウザに Home Assistant の画面が開きます。いつもの名前とパスワードでサインインしてください。JARVIS には、パスワードは伝わりません。"
_MAKE = (
    "Home Assistant がまだないときは、このパソコンの中に作れます。"
    f"（空きが約 8 GB、メモリを 2 GB 使います。{markup.link(GUIDE, '詳しく')}）"
)
_NOWHERE = "この部屋は決めない"


class Connecting(QDialog):
    """The window does what is wanted here."""

    # From now on JARVIS goes to another Home Assistant, or to none, or is in another room.
    changed = Signal(object)
    # What JARVIS may use is different now.
    chosen = Signal()

    def __init__(self, config: Config, worker: Worker, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("家電をつなぐ")
        self.setMinimumSize(660, 520)
        self._config = config
        self._worker = worker
        self._jobs: list[Job] = []
        self._gone = False
        self._building: Job | None = None
        # What was ticked or not a moment ago, and Home Assistant has not heard of yet
        self._ticked: dict[str, bool] = {}

        self._said = _words("")
        self._said.setProperty("kind", "dim")
        self._pages = QStackedWidget()
        for page in (self._first_page(), self._machine_page(), self._things_page()):
            self._pages.addWidget(page)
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
        if config.home.url and keys.find(sign_in.KEY):
            self._look_at_things()
        else:
            self._look_for_it()

    def done(self, how: int) -> None:
        self._gone = True
        for job in self._jobs:
            job.stop()
        super().done(how)

    # The pages

    def _first_page(self) -> QWidget:
        page, column = _page("家電をつなぐ")
        column.addWidget(_words(_ABOUT))
        self._where = QComboBox()
        self._where.setEditable(True)
        self._where.setLineEdit(typed := QLineEdit())
        typed.setPlaceholderText("例: http://homeassistant.local:8123")
        self._where.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._where.setAccessibleName("Home Assistant のアドレス")
        self._again = QPushButton("探し直す")
        self._again.clicked.connect(self._look_for_it)
        row = QHBoxLayout()
        row.addWidget(QLabel("アドレス"))
        row.addWidget(self._where, 1)
        row.addWidget(self._again)
        column.addLayout(row)
        self._found = _words("")
        self._found.setProperty("kind", "dim")
        column.addWidget(self._found)
        column.addWidget(_words(_FIRST))
        self._begin = QPushButton("つなぐ")
        self._begin.setProperty("kind", "main")
        self._begin.clicked.connect(lambda: self._sign_in())
        self._stop_waiting = QPushButton("やめる")
        self._stop_waiting.clicked.connect(self._give_up)
        self._stop_waiting.hide()
        buttons = QHBoxLayout()
        buttons.addWidget(self._begin)
        buttons.addWidget(self._stop_waiting)
        buttons.addStretch()
        column.addLayout(buttons)
        self._token = QLineEdit()
        self._token.setEchoMode(QLineEdit.EchoMode.Password)
        self._token.setPlaceholderText(
            "Home Assistant で作ったトークンを貼り付けて Enter（ブラウザを使わないとき）"
        )
        self._token.setAccessibleName("Home Assistant のトークン")
        self._token.returnPressed.connect(self._sign_in)
        column.addWidget(self._token)
        column.addStretch()
        make = _words(_MAKE, plain=False)
        make.setOpenExternalLinks(True)
        column.addWidget(make)
        self._make = QPushButton("このパソコンに作る…")
        self._make.clicked.connect(self._build)
        column.addWidget(self._make, 0, Qt.AlignmentFlag.AlignLeft)
        return page

    def _machine_page(self) -> QWidget:
        page, column = _page("Home Assistant を作る")
        self._report = Report()
        self._report.followed.connect(lambda link: QDesktopServices.openUrl(QUrl(link)))
        column.addWidget(self._report, 1)
        self._stop = QPushButton("中止")
        self._stop.clicked.connect(self._stop_building)
        column.addWidget(self._stop, 0, Qt.AlignmentFlag.AlignLeft)
        return page

    def _things_page(self) -> QWidget:
        page, column = _page("家電")
        self._state = _words("")
        column.addWidget(self._state)
        self._room = QComboBox()
        self._room.setAccessibleName("JARVIS がいる部屋")
        self._room.activated.connect(self._room_chosen)
        row = QHBoxLayout()
        row.addWidget(QLabel("JARVIS がいる部屋"))
        row.addWidget(self._room)
        row.addStretch()
        column.addLayout(row)
        room = _words("部屋を言わずに「電気をつけて」と言うと、この部屋の照明をつけます。")
        room.setProperty("kind", "dim")
        column.addWidget(room)
        column.addWidget(QLabel("JARVIS に使わせる家電"))
        self._things = QTreeWidget()
        self._things.setHeaderHidden(True)
        self._things.setAccessibleName("JARVIS に使わせる家電")
        self._things.itemChanged.connect(self._checked)
        column.addWidget(self._things, 1)
        again, page_, off = (
            QPushButton("読み直す"),
            QPushButton("Home Assistant を開く"),
            QPushButton("つながないようにする"),
        )
        again.clicked.connect(self._look_at_things)
        page_.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self._config.home.url)))
        off.clicked.connect(self._disconnect)
        buttons = QHBoxLayout()
        for button in (again, page_, off):
            buttons.addWidget(button)
        buttons.addStretch()
        column.addLayout(buttons)
        return page

    # Finding it, and getting in

    def _look_for_it(self) -> None:
        self._pages.setCurrentIndex(0)
        self._again.setEnabled(False)
        self._found.setText("このネットワークの中を探しています…")
        before = [self._config.home.url] if self._config.home.url else []

        def over(job: Job) -> None:
            self._again.setEnabled(True)
            urls: Sequence[str] = job.result or ()
            typed = self._where.currentText()
            self._where.clear()
            self._where.addItems(list(urls))
            if typed and typed not in urls:
                self._where.setEditText(typed)
            self._found.setText(
                "Home Assistant が見つかりました。"
                if urls
                else "見つかりませんでした。アドレスがわかれば、入力してください。"
            )

        self._do(sign_in.look_for(before), over)

    def _sign_in(self) -> None:
        token = self._token.text().strip()
        try:
            url = sign_in.address(self._where.currentText())
        except sign_in.NotConnected as error:
            self._said.setText(str(error))
            return
        if not sign_in.is_private(url):
            self._said.setText(sign_in.NOT_PRIVATE)
            return
        self._connecting(True)
        self._said.setText("" if token else "ブラウザでサインインしてください。終わったら、ここに戻ります…")

        def open_page(address: str) -> None:
            self._worker.tell(lambda: QDesktopServices.openUrl(QUrl(address)))

        def over(job: Job) -> None:
            self._connecting(False)
            if job.error or job.result is None:
                self._said.setText(str(job.error or "やめました。"))
                return
            self._token.clear()
            self._said.setText("")
            self._take(settings.load())
            self._look_at_things()

        self._do(sign_in.connect(url, open_page, token), over)

    def _connecting(self, now: bool) -> None:
        for part in (self._begin, self._where, self._again, self._make, self._token):
            part.setEnabled(not now)
        self._stop_waiting.setVisible(now)

    def _give_up(self) -> None:
        for job in self._jobs:
            job.stop()

    def _take(self, config: Config) -> None:
        self._config = config
        self.changed.emit(config)

    def _disconnect(self) -> None:
        try:
            sign_in.disconnect()
        except (ConfigError, keys.KeyStoreError, OSError) as error:
            self._said.setText(str(error))
            return
        self._said.setText("つながないようにしました。")
        self._take(settings.load())
        self._look_for_it()

    # Making one

    def _build(self) -> None:
        folder = self._config.folders.home
        if why := machine.trouble(folder):
            self._said.setText(why)
            return
        self._said.setText("")
        self._report.clear()
        self._pages.setCurrentIndex(1)
        self._stop.setText("中止")
        telling = Telling(self._worker, self._report)

        async def work() -> str:
            return await machine.build(folder, telling)

        def over(job: Job) -> None:
            self._stop.setText("戻る")
            if job.error or not job.result:
                self._report.say(str(job.error or "中止しました。"))
                return
            url = str(job.result)
            try:
                self._take(settings.change({"home.machine": True}))
            except (ConfigError, OSError) as error:
                self._report.say(str(error))
            self._report.say(
                "できました。ブラウザで、名前とパスワードを決めてください。"
                "Home Assistant の画面で家電を足したら、ここに戻って「つなぐ」を押します。"
            )
            self._where.setEditText(url)
            QDesktopServices.openUrl(QUrl(url))

        self._building = self._do(work(), over)

    def _stop_building(self) -> None:
        if self._building and self._building.running:
            self._stop.setText("中止しています…")
            self._building.stop()
        else:
            self._pages.setCurrentIndex(0)

    # What JARVIS may use

    def _look_at_things(self) -> None:
        self._pages.setCurrentIndex(2)
        self._state.setText("家電を調べています…")
        self._things.setEnabled(False)
        home, key = self._config.home, keys.find(sign_in.KEY) or ""

        async def look() -> tuple[str, list[str], list[dict[str, Any]]]:
            async with visit(home.url, key) as link:
                return link.name, [place.name for place in link.house.places], await link.everything()

        def over(job: Job) -> None:
            if job.error or job.result is None:
                self._state.setText(f"Home Assistant につながりません: {job.error or ''}")
                return
            self._show_things(*job.result)

        self._do(look(), over)

    def _show_things(self, name: str, rooms: Sequence[str], things: Sequence[dict[str, Any]]) -> None:
        many = sum(thing["open"] for thing in things)
        self._state.setText(f"「{name}」とつながっています。{len(things)} 個のうち {many} 個を使えます。")
        self._room.clear()
        self._room.addItem(_NOWHERE, "")
        for room in rooms:
            self._room.addItem(room, room)
        self._room.setCurrentIndex(max(0, self._room.findData(self._config.home.room)))
        self._things.blockSignals(True)
        self._things.clear()
        groups: dict[str, QTreeWidgetItem] = {}
        order = {room: number for number, room in enumerate(rooms)}
        for thing in sorted(things, key=lambda t: (order.get(t["room"], len(order)), t["kind"], t["name"])):
            room = thing["room"] or "部屋が決まっていないもの"
            if room not in groups:
                groups[room] = QTreeWidgetItem(self._things, [room])
                groups[room].setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsUserCheckable
                    | Qt.ItemFlag.ItemIsAutoTristate
                )
            name, kind = thing["name"], thing["kind"]
            item = QTreeWidgetItem(groups[room], [name if kind in name else f"{name}（{kind}）"])
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            item.setData(0, Qt.ItemDataRole.UserRole, thing["id"])
            item.setCheckState(0, Qt.CheckState.Checked if thing["open"] else Qt.CheckState.Unchecked)
        self._things.expandAll()
        self._things.blockSignals(False)
        self._things.setEnabled(True)
        if things and not many:
            self._said.setText("使わせたい家電にチェックを入れてください。")

    def _checked(self, item: QTreeWidgetItem, _: int) -> None:
        """One was ticked, or a whole room. All of them go in one piece once the clicking is over."""
        if item.childCount():
            return
        id = item.data(0, Qt.ItemDataRole.UserRole)
        first = not self._ticked
        self._ticked[id] = item.checkState(0) is Qt.CheckState.Checked
        if first:
            self._worker.tell(self._open_up)

    def _open_up(self) -> None:
        ticked, self._ticked = self._ticked, {}
        home, key = self._config.home, keys.find(sign_in.KEY) or ""

        async def work() -> None:
            async with visit(home.url, key) as link:
                for now in (True, False):
                    if things := [id for id, open in ticked.items() if open is now]:
                        await link.open_up(things, now)

        def over(job: Job) -> None:
            if job.error:
                self._said.setText(f"変えられませんでした: {job.error}")
                self._look_at_things()
                return
            self._said.setText("")
            self.chosen.emit()

        self._do(work(), over)

    def _room_chosen(self, index: int) -> None:
        try:
            self._take(settings.change({"home.room": self._room.itemData(index)}))
        except (ConfigError, OSError) as error:
            self._said.setText(str(error))

    def _do(self, work: Any, then: Callable[[Job], None]) -> Job:
        job = Job(self._worker, work, lambda job: None if self._gone else then(job))
        self._jobs = [before for before in self._jobs if before.running] + [job]
        return job


def _page(title: str) -> tuple[QWidget, QVBoxLayout]:
    page = QWidget()
    column = QVBoxLayout(page)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(10)
    head = QLabel(title)
    head.setProperty("kind", "title")
    column.addWidget(head)
    return page, column


def _words(text: str, *, plain: bool = True) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText if plain else Qt.TextFormat.RichText)
    return label
