"""The settings: everything that users are likely to change. The rest is in config.toml."""

import asyncio
from collections.abc import Callable, Coroutine
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import autostart, keys, places, register, team
from .. import config as settings
from ..config import Config, ConfigError, VoiceConfig, value_of
from ..core.cloud import PROVIDERS, Provider
from ..core.model import ModelError
from ..core.ollama import client, installed
from ..gateway.permissions import PERMISSIONS, WORDS
from ..initiative.subjects import SUBJECTS
from ..voice.sound import AudioError
from ..voice.tts import VoiceError, voices
from . import desktop, markup
from .folders import FolderList
from .parts import Choice, Decimal, Whole
from .prepare import fill_models
from .worker import Job

TABS = ("全般", "声", "マイク", "AI", "クラウド", "許可", "記憶と提案")

_USUAL = "Windows の既定の機器"
# As wide as the fields of a page can be
_WIDEST = 560
_OTHER = "ほかの Ollama のモデル…"
_USE = {
    "ask": "手元のモデルが答えられないとき、送ってよいか毎回聞く",
    "auto": "必要なときは、聞かずに送る",
    "off": "使わない（外に何も送らない）",
}
_FIRST = {"local": "手元のモデル", "cloud": "クラウドの AI（自動で選ぶ）"} | {
    p.id: p.name for p in PROVIDERS.values()
}


@dataclass
class Choices:
    """What there is to choose from on this computer."""

    voices: dict[str, dict[str, int]] = field(default_factory=dict)
    microphones: list[str] = field(default_factory=list)
    loudspeakers: list[str] = field(default_factory=list)
    models: list[str] = field(default_factory=list)


async def choices(config: Config) -> Choices:
    """Looks for it. What can't be found out stays empty."""
    found = Choices()
    with suppress(OSError, AudioError):
        from ..voice import audio

        found.microphones, found.loudspeakers = audio.names("input"), audio.names("output")

    async def look_for_voices() -> None:
        with suppress(VoiceError):
            async with client(config.voice.url) as http:
                found.voices = await voices(http)

    async def look_for_models() -> None:
        with suppress(ModelError):
            async with client(config.ollama_url) as http:
                found.models = await installed(http)

    await asyncio.gather(look_for_voices(), look_for_models())
    return found


class Settings(QDialog):
    """Shows how everything is set. What was changed is asked for with `changes`."""

    # The user wants to go to the page where JARVIS is set up; "hear": and try out the microphone at once.
    elsewhere = Signal(str)

    def __init__(
        self,
        config: Config,
        run: Callable[[Coroutine[Any, Any, Any], Callable[[Job], None]], Job],
        sample: Callable[[VoiceConfig], Coroutine[Any, Any, None]] | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("JARVIS の設定")
        self.resize(640, 600)
        self._config = config
        self._run = run
        self._jobs: list[Job] = []
        self._closed = False
        self._sample = sample
        self._found = Choices()
        # By the names of the settings: how to read what is chosen, and how to choose.
        self._fields: dict[str, tuple[Callable[[], object], Callable[[Any], object]]] = {}
        # Whether a key was added or taken away. That is done at once and not only at the end.
        self.keys_changed = False
        self._keys = [Key(provider, self._do) for provider in PROVIDERS.values()]
        # Whether it closes as soon as the keys that were pasted are registered.
        self._saving = False

        self._tabs = QTabWidget()
        for name, page in zip(
            TABS,
            (
                *(self._general(), self._voice(), self._mic(), self._ai(), self._cloud(), self._allow()),
                self._by_itself(),
            ),
            strict=True,
        ):
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            area.setWidget(page)
            self._tabs.addTab(area, name)
        buttons = QDialogButtonBox()
        save = buttons.addButton("保存", QDialogButtonBox.ButtonRole.AcceptRole)
        save.setProperty("kind", "main")
        buttons.addButton("やめる", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        column = QVBoxLayout(self)
        column.addWidget(self._tabs)
        column.addWidget(buttons)

        for name, (_, choose) in self._fields.items():
            choose(value_of(config, name))
        self._do(choices(config), self._offer)

    def go_to(self, tab: str) -> None:
        if tab in TABS:
            self._tabs.setCurrentIndex(TABS.index(tab))

    def changes(self) -> dict[str, object]:
        """What the user has changed, by the names of the settings."""
        chosen = {name: read() for name, (read, _) in self._fields.items()}
        return {name: value for name, value in chosen.items() if value != value_of(self._config, name)}

    def has(self, model: str) -> bool:
        """Whether this computer has this model already."""
        return model in self._found.models

    def _do(self, work: Coroutine[Any, Any, Any], then: Callable[[Job], None]) -> None:
        """Has something done over there. It ends with this window, and what comes too late is not heard."""
        self._jobs.append(self._run(work, lambda job: None if self._closed else then(job)))

    def done(self, how: int) -> None:
        self._closed = True
        for job in self._jobs:
            job.stop()
        super().done(how)

    def accept(self) -> None:
        # Whoever pastes a key and saves wants to have it registered.
        pasted = [key for key in self._keys if key.pasted]
        self._saving = bool(pasted)
        for key in pasted:
            key.register()
        if pasted:
            self.go_to("クラウド")
            return
        try:
            if values := self.changes():
                settings.change(values)
            if self._autostart.isChecked() != autostart.is_on(settings.home()):
                if self._autostart.isChecked():
                    autostart.switch_on(settings.home())
                else:
                    autostart.switch_off()
        except (ConfigError, autostart.NotPossible, OSError) as error:
            QMessageBox.warning(self, "JARVIS の設定", str(error))
            return
        super().accept()

    # The pages

    def _general(self) -> QWidget:
        page, form = _page()
        place = QLabel(self._config.models_path or "いつもの場所")
        place.setWordWrap(True)
        form.addRow("大きいファイルの置き場所", place)
        form.addRow("", self._button("「準備と点検」で変える…", lambda: self._leave("prepare")))
        self._autostart = QCheckBox("Windows と一緒に起動する（最小化して待機）")
        self._autostart.setChecked(autostart.is_on(settings.home()))
        form.addRow("起動", self._autostart)
        back = QCheckBox("急に止まったり固まったりしたら、起動し直す")
        self._fields["comes_back"] = back.isChecked, back.setChecked
        form.addRow("", back)
        where = Where()
        self._fields["weather.place"] = where.name, where.choose
        form.addRow("天気の場所", where)
        form.addRow("", _Small("その場所の緯度と経度だけを、天気予報の Open-Meteo に送ります。"))
        self._iconed = _Small("")
        form.addRow("", self._button("デスクトップにアイコンを置く", self._make_icon))
        form.addRow("", self._iconed)
        files = QHBoxLayout()
        files.setSpacing(8)
        files.addWidget(self._button("config.toml を開く", partial(desktop.open_file, "config.toml")))
        files.addWidget(self._button("記録のフォルダを開く", partial(desktop.open_file, "data/logs")))
        files.addStretch()
        form.addRow("ファイル", files)
        form.addRow(
            "",
            _Small("ここにない設定は config.toml で変えられます。変えたら JARVIS を起動し直してください。"),
        )
        return page

    def _voice(self) -> QWidget:
        page, form = _page()
        self._speaker, self._style = Choice(), Choice()
        self._speaker.currentTextChanged.connect(self._offer_styles)
        form.addRow("声", self._speaker)
        form.addRow("スタイル", self._style)
        self._fields["voice.speaker"] = self._speaker.currentText, partial(_choose_text, self._speaker)
        self._fields["voice.style"] = self._style.currentText, partial(_choose_text, self._style)
        form.addRow("話す速さ", self._decimal("voice.speed", 0.5, 2, 0.05))
        form.addRow("高さ", self._decimal("voice.pitch", -0.15, 0.15, 0.01))
        form.addRow("抑揚", self._decimal("voice.intonation", 0, 2, 0.1))
        form.addRow("音量", self._decimal("voice.volume", 0, 2, 0.1))
        self._try = self._button("聞いてみる", self._listen)
        self._try.setEnabled(self._sample is not None)
        self._tried = _Small("" if self._sample else "声を試すには、JARVIS を起動しておいてください。")
        form.addRow("", self._try)
        form.addRow("", self._tried)
        self._loudspeaker = self._device("voice.device")
        form.addRow("スピーカー", self._loudspeaker)
        form.addRow(
            "",
            _Small(
                "声は VOICEVOX です。録音などを公開するときは「VOICEVOX:青山龍星」のように、声の名前を書いてください。"
            ),
        )
        return page

    def _mic(self) -> QWidget:
        page, form = _page()
        self._microphone = self._device("mic.device")
        form.addRow("マイク", self._microphone)
        form.addRow("声の拾いやすさ", self._decimal("mic.sensitivity", 0.1, 0.9, 0.05))
        form.addRow("", _Small("雑音に反応するなら下げ、声を拾わないなら上げます。"))
        form.addRow("話し終わりとみなす間", self._decimal("mic.end_silence", 0.3, 3, 0.1, " 秒"))
        form.addRow("待機に戻るまで", self._decimal("mic.idle_after", 0, 86400, 5, " 秒", decimals=0))
        form.addRow("", _Small("この時間だけ会話がなければ、呼ばれるのを待ちます。0 なら戻りません。"))
        claps = QCheckBox("手を 2 回たたいて呼べるようにする")
        self._fields["mic.claps"] = claps.isChecked, claps.setChecked
        form.addRow("拍手", claps)
        form.addRow("拍手とみなす大きさ", self._decimal("mic.clap_level", -60, -3, 1, " dB", decimals=0))
        form.addRow("", _Small("物音に反応するなら、-25 dB など、0 に近い値にします。"))
        form.addRow("", self._button("聞こえ方を確かめる…", lambda: self._leave("hear")))
        return page

    def _ai(self) -> QWidget:
        page, form = _page()
        self._model = Choice()
        self._model.activated.connect(self._ask_for_model)
        self._fields["expert.model"] = self._model.currentData, partial(self._offer_models, ())
        form.addRow("手元の AI モデル", self._model)
        form.addRow("", _Small("まだ入っていないモデルは、保存したあと「準備と点検」で入れます。"))
        form.addRow("一度に読める長さ", self._whole("expert.context", 2048, 131072, 1024, " トークン"))
        form.addRow("", _Small("長くするほど VRAM を使います。"))
        form.addRow("答えの長さの上限", self._whole("expert.max_tokens", 16, 32768, 256, " トークン"))
        keep = QCheckBox("いつも VRAM に置いておく")
        self._fields["expert.keep_loaded"] = keep.isChecked, keep.setChecked
        form.addRow("", keep)
        form.addRow(
            "", _Small("外すと、5 分使わなければ VRAM を空けます。ゲームや画像生成と一緒に使うときに。")
        )
        return page

    def _cloud(self) -> QWidget:
        page, form = _page()
        use, first = Choice(), Choice()
        for name, box, known in (("cloud.use", use, _USE), ("cloud.first", first, _FIRST)):
            for value, text in known.items():
                box.addItem(text, value)
            self._fields[name] = box.currentData, partial(_choose_data, box)
        form.addRow("クラウドの AI", use)
        form.addRow("最初に答える AI", first)
        for key in self._keys:
            form.addRow(key.provider.name, key)
            key.changed.connect(self._key_changed)
            key.refused.connect(partial(self._key_refused, key))
        form.addRow("1 日に送る回数の上限", self._whole("cloud.daily_requests", 0, 100000, 10, " 回"))
        form.addRow("1 か月の料金の上限", self._decimal("cloud.monthly_dollars", 0, 1000, 1, " ドル"))
        form.addRow("", _Small("0 なら、OpenRouter の無料のモデルだけを使います。"))
        form.addRow("", _Small(team.usage(self._config).summary()))
        return page

    def _allow(self) -> QWidget:
        page, form = _page()
        form.addRow(
            _Small(
                "JARVIS が確認せずにしてよいことを決めます。「毎回確認する」では、実行する前に「はい」か「いいえ」を聞きます。"
                "元に戻せないことや、家に入れてしまうことは、確認なしにはできません。"
            )
        )
        for one in PERMISSIONS:
            box = Choice()
            for choice in one.choices:
                box.addItem(WORDS[choice], choice.value)
            self._fields[f"allow.{one.id}"] = box.currentData, partial(_choose_data, box)
            form.addRow(one.name, box)
            form.addRow("", _Small(one.about))
        folders = FolderList()
        self._fields["pc.folders"] = folders.chosen, folders.choose
        form.addRow("使ってよいフォルダ", folders)
        form.addRow("", _Small("JARVIS がファイルを読み書きするのは、選んだフォルダの中だけです。"))
        return page

    def _by_itself(self) -> QWidget:
        """What JARVIS keeps in mind, and what it says and does without having been asked just then."""
        page, form = _page()
        learn = QCheckBox("会話の中から、好みや習慣などを自分で覚える")
        self._fields["memory.learn"] = learn.isChecked, learn.setChecked
        form.addRow("記憶", learn)
        form.addRow("", _Small("覚えたことは「記憶」のページで見られます。直すことも、消すこともできます。"))
        form.addRow("会話の記録を残す", self._whole("memory.days", 1, 36500, 30, " 日"))
        papers = FolderList()
        self._fields["memory.folders"] = papers.chosen, papers.choose
        form.addRow("答えに使う書類", papers)
        form.addRow(
            "",
            _Small(
                "選んだフォルダの PDF・Word・メモなどを読んでおき、答えるときに調べます。外には送りません。"
            ),
        )
        topics = Topics()
        self._fields["suggest.subjects"] = topics.chosen, topics.choose
        form.addRow("自分から話すこと", topics)
        hours = QHBoxLayout()
        hours.setSpacing(8)
        hours.addWidget(self._whole("suggest.quiet_from", 0, 23, 1, " 時から"))
        hours.addWidget(self._whole("suggest.quiet_to", 0, 23, 1, " 時まで"))
        hours.addStretch()
        form.addRow("話しかけない時間", hours)
        form.addRow("1 日に話しかける回数", self._whole("suggest.most", 0, 100, 1, " 回まで"))
        form.addRow("", _Small("危険・予定・あいさつは、数えません。"))
        wake = QCheckBox("スリープ中でも、起こして鳴らす")
        self._fields["later.wake"] = wake.isChecked, wake.setChecked
        form.addRow("タイマーとアラーム", wake)
        form.addRow("鳴るときの音量の下限", self._whole("later.volume", 0, 100, 5, " %"))
        form.addRow(
            "", _Small("パソコンの音量がこれより小さければ、鳴っている間だけ上げます。0 なら変えません。")
        )
        return page

    def _key_changed(self) -> None:
        self.keys_changed = True
        if self._saving:
            self.accept()

    def _key_refused(self, key: "Key") -> None:
        self._saving = False
        area = self._tabs.currentWidget()
        if isinstance(area, QScrollArea):
            area.ensureWidgetVisible(key)

    # The fields

    def _decimal(
        self, name: str, low: float, high: float, step: float, unit: str = "", *, decimals: int = 2
    ) -> QWidget:
        box = Decimal()
        box.setDecimals(decimals)
        box.setRange(low, high)
        box.setSingleStep(step)
        box.setSuffix(unit)
        # A value from config.toml with more digits is no change just because it is shown with fewer.
        shown: dict[float, float] = {}

        def choose(value: float) -> None:
            box.setValue(value)
            shown[box.value()] = value

        self._fields[name] = (lambda: shown.get(box.value(), round(box.value(), decimals))), choose
        return box

    def _whole(self, name: str, low: int, high: int, step: int, unit: str) -> QWidget:
        box = Whole()
        box.setRange(low, high)
        box.setSingleStep(step)
        box.setSuffix(unit)
        box.setGroupSeparatorShown(True)
        self._fields[name] = box.value, box.setValue
        return box

    def _device(self, name: str) -> QComboBox:
        box = Choice()
        box.addItem(_USUAL, "")
        self._fields[name] = box.currentData, partial(_choose_data, box)
        return box

    # What is offered

    def _offer(self, job: Job) -> None:
        """Comes a moment after the window: what there is on this computer."""
        self._found = found = job.result or Choices()
        for box, names in ((self._microphone, found.microphones), (self._loudspeaker, found.loudspeakers)):
            for name in names:
                if box.findData(name) < 0:
                    box.addItem(name, name)
        if found.voices:
            speaker, style = self._speaker.currentText(), self._style.currentText()
            self._speaker.addItems([name for name in found.voices if name != speaker])
            self._offer_styles(speaker)
            _choose_text(self._style, style)
        self._offer_models(tuple(found.models), self._model.currentData())

    def _offer_styles(self, speaker: str) -> None:
        if styles := self._found.voices.get(speaker):
            before = self._style.currentText()
            self._style.clear()
            self._style.addItems(list(styles))
            self._style.setCurrentIndex(max(0, self._style.findText(before)))

    def _offer_models(self, others: tuple[str, ...], current: str) -> None:
        # The quick model is no use for real work.
        fill_models(self._model, current, tuple(name for name in others if name != self._config.quick.model))
        self._model.addItem(_OTHER, None)

    def _ask_for_model(self, index: int) -> None:
        if self._model.itemData(index) is not None:
            return
        name, sure = QInputDialog.getText(
            self, "手元の AI モデル", "Ollama のモデルの名前（ollama.com/library にあるもの）"
        )
        self._offer_models((), name.strip() if sure and name.strip() else self._config.expert.model)

    # What the buttons do

    def _button(self, text: str, action: Callable[[], object]) -> QPushButton:
        button = QPushButton(text)
        button.clicked.connect(lambda: action())
        return button

    def _leave(self, where: str) -> None:
        self.reject()
        self.elsewhere.emit(where)

    def _make_icon(self) -> None:
        try:
            desktop.make_icon()
            self._iconed.setText("デスクトップとスタートメニューに置きました。")
        except OSError as error:
            self._iconed.setText(f"置けません: {error}")

    def _listen(self) -> None:
        if not self._sample:
            return
        chosen = {
            name.removeprefix("voice."): read()
            for name, (read, _) in self._fields.items()
            if name.startswith("voice.")
        }
        voice = VoiceConfig(**{**vars(self._config.voice), **chosen})
        self._try.setEnabled(False)

        def over(job: Job) -> None:
            self._try.setEnabled(True)
            self._tried.setText(str(job.error or ""))

        self._do(self._sample(voice), over)


class Topics(QWidget):
    """What JARVIS may speak of without having been asked."""

    def __init__(self) -> None:
        super().__init__()
        self._boxes = {subject.id: QCheckBox(subject.name) for subject in SUBJECTS}
        # In config.toml they may stand in another order, which is no change.
        self._given: tuple[str, ...] = ()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        for subject in SUBJECTS:
            about = _Small(subject.about)
            about.setContentsMargins(24, 0, 0, 6)
            column.addWidget(self._boxes[subject.id])
            column.addWidget(about)

    def chosen(self) -> tuple[str, ...]:
        chosen = tuple(id for id, box in self._boxes.items() if box.isChecked())
        return self._given if set(chosen) == set(self._given) else chosen

    def choose(self, subjects: tuple[str, ...]) -> None:
        self._given = subjects
        for id, box in self._boxes.items():
            box.setChecked(id in subjects)


class Where(QWidget):
    """A prefecture, and a town in it."""

    def __init__(self) -> None:
        super().__init__()
        self._prefecture, self._town = Choice(), Choice()
        self._prefecture.setAccessibleName("都道府県")
        self._town.setAccessibleName("市区町村")
        self._prefecture.addItem("調べない", "")
        for name in places.prefectures():
            self._prefecture.addItem(name, name)
        self._prefecture.currentIndexChanged.connect(self._offer_towns)
        # In config.toml it may be written in another way, which is no change.
        self._given = ("", "")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self._prefecture)
        row.addWidget(self._town, 1)
        self._offer_towns()

    def name(self) -> str:
        chosen = str(self._town.currentData() or "")
        shown, given = self._given
        return given if chosen == shown else chosen

    def choose(self, name: str) -> None:
        place = places.find(name)
        self._prefecture.setCurrentIndex(self._prefecture.findData(place.prefecture if place else ""))
        self._town.setCurrentIndex(max(0, self._town.findData(place.name if place else "")))
        self._given = (place.name if place else "", name)

    def _offer_towns(self) -> None:
        self._town.clear()
        for place in places.towns(self._prefecture.currentData()):
            self._town.addItem(place.town or "（市区町村を選ばない）", place.name)
        self._town.setEnabled(self._town.count() > 0)


class Key(QWidget):
    """The key of a service. It is never shown, and goes nowhere but to the service and to Windows."""

    # One was registered or taken away.
    changed = Signal()
    refused = Signal()

    def __init__(
        self, provider: Provider, do: Callable[[Coroutine[Any, Any, Any], Callable[[Job], None]], None]
    ) -> None:
        super().__init__()
        self.provider = provider
        self._do = do
        # What the service did not accept is not tried again, unless the user asks for it.
        self._wrong = ""
        self._state = QLabel()
        self._entry = QLineEdit()
        self._entry.setEchoMode(QLineEdit.EchoMode.Password)
        self._entry.setPlaceholderText("APIキーを貼り付け")
        self._entry.setAccessibleName(f"{provider.name} の APIキー")
        self._entry.returnPressed.connect(self.register)
        self._add, self._forget = QPushButton("登録"), QPushButton("消す")
        self._add.clicked.connect(self.register)
        self._forget.clicked.connect(self._take_back)
        self._said = _Small("")
        about = _Small(f"{markup.link(provider.key_page, 'キーを作るページ')}　{provider.terms}")
        about.setOpenExternalLinks(True)
        line = QHBoxLayout()
        line.addWidget(self._entry, 1)
        line.addWidget(self._add)
        line.addWidget(self._forget)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 2, 0, 10)
        column.setSpacing(5)
        column.addWidget(self._state)
        column.addLayout(line)
        column.addWidget(self._said)
        column.addWidget(about)
        self._show()

    @property
    def pasted(self) -> bool:
        """Whether there is one that is waiting to be registered."""
        return self._entry.text() not in ("", self._wrong)

    def register(self) -> None:
        if self._add.isEnabled():
            self._show("確かめています…")
            self._add.setEnabled(False)
            self._wrong = ""
            self._do(register.register(self.provider, self._entry.text()), self._tried)

    def _tried(self, job: Job) -> None:
        self._show(str(job.error or job.result))
        if job.error:
            self._wrong = self._entry.text()
            self.refused.emit()
        else:
            self._entry.clear()
            self.changed.emit()

    def _take_back(self) -> None:
        try:
            keys.forget(self.provider)
        except keys.KeyStoreError as error:
            self._show(str(error))
        else:
            self._show("消しました。")
            self.changed.emit()

    def _show(self, said: str = "") -> None:
        state = register.state(self.provider)
        self._state.setText(f"APIキー: {state}")
        self._forget.setEnabled(state == "登録済み")
        self._add.setEnabled(True)
        self._said.setText(said)
        self._said.setVisible(bool(said))


def _page() -> tuple[QWidget, QFormLayout]:
    page = QWidget()
    form = QFormLayout(page)
    form.setContentsMargins(16, 16, 16, 16)
    form.setVerticalSpacing(8)
    form.setHorizontalSpacing(16)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
    return page, form


class _Small(QLabel):
    """Small print. It takes a second line only if there is no room for all of it in one."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.setProperty("kind", "dim")
        self.setWordWrap(True)

    def sizeHint(self) -> QSize:
        width = min(self.fontMetrics().horizontalAdvance(self.text()) + 4, _WIDEST)
        return QSize(width, self.heightForWidth(width))


def _choose_text(box: QComboBox, text: str) -> None:
    if box.findText(text) < 0:
        box.addItem(text)
    box.setCurrentText(text)


def _choose_data(box: QComboBox, value: object) -> None:
    if box.findData(value) < 0:
        box.addItem(str(value), value)
    box.setCurrentIndex(box.findData(value))
