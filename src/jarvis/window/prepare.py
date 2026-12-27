"""The page on which JARVIS is set up, checked and tried out."""

import shutil
import sys
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import config as settings
from .. import install, moving, services
from ..config import Config
from ..system import Gpu
from .look import AMBER, DIM
from .report import Report

_ABOUT = (
    "JARVIS が使うものを、それぞれの公式の配布元からダウンロードします（約 12 GB）。"
    "足りないものだけを入れるので、途中で止めても続きから始められます。"
)
# The models that have been tried with JARVIS. The bigger one does not fit into 8 GB.
MODELS = {
    "gemma4:12b-it-qat": "Gemma 4 12B（VRAM 10 GB 以上）",
    "qwen3.5:9b": "Qwen3.5 9B（VRAM 8 GB）",
}
_BIG, _SMALLER = MODELS
_BIG_NEEDS = 9500


class Preparation(QWidget):
    """The window does what is wanted here; this only shows it."""

    # "install", "check" or "hear"
    wanted = Signal(str)
    stopped = Signal()
    left = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._config = Config()
        self._usual = ""
        self._place = ""
        title = QLabel("準備と点検")
        title.setProperty("kind", "title")
        about = QLabel(_ABOUT)
        about.setProperty("kind", "dim")
        about.setWordWrap(True)

        self._shown_place = QLineEdit()
        self._shown_place.setReadOnly(True)
        self._shown_place.setAccessibleName("大きいファイルの置き場所")
        self._choose = QPushButton("選ぶ…")
        self._choose.clicked.connect(self._ask_for_place)
        self._reset = QPushButton("いつもの場所")
        self._reset.setToolTip("Ollama のいつもの場所と、JARVIS のフォルダに戻します")
        self._reset.clicked.connect(lambda: self.put_into(""))
        place = QHBoxLayout()
        place.addWidget(self._shown_place, 1)
        place.addWidget(self._choose)
        place.addWidget(self._reset)
        self._room = _dim("")
        self._carried = _dim("")
        self._tidy = QCheckBox("前の場所からは消す（Ollama アプリでも同じモデルを使うなら、外してください）")
        self._tidy.setChecked(True)

        self._model = QComboBox()
        self._model.setAccessibleName("手元の AI モデル")
        # How much there is to fetch and to carry depends on it.
        self._model.activated.connect(lambda: self.put_into(self._place))
        self._gpu = _dim("GPU を調べています…")

        self._icon = QCheckBox("デスクトップにアイコンを置く")
        self._icon.setChecked(True)
        self._autostart = QCheckBox("Windows と一緒に起動する（最小化して待機）")
        for box in (self._icon, self._autostart):
            box.setEnabled(sys.platform == "win32")
        boxes = QHBoxLayout()
        boxes.addWidget(self._icon)
        boxes.addSpacing(18)
        boxes.addWidget(self._autostart)
        boxes.addStretch()

        self._form = QFrame()
        self._form.setProperty("kind", "panel")
        form = QVBoxLayout(self._form)
        form.setContentsMargins(16, 12, 16, 12)
        form.setSpacing(6)
        form.addWidget(QLabel("AI モデルなど、大きいファイルの置き場所"))
        form.addLayout(place)
        form.addWidget(self._room)
        form.addWidget(self._carried)
        form.addWidget(self._tidy)
        form.addSpacing(6)
        form.addWidget(QLabel("手元の AI モデル"))
        form.addWidget(self._model)
        form.addWidget(self._gpu)
        form.addSpacing(6)
        form.addLayout(boxes)

        self._install = _button("準備を始める", lambda: self.wanted.emit("install"))
        self._install.setProperty("kind", "main")
        self._check = _button("点検する", lambda: self.wanted.emit("check"))
        self._check.setToolTip("足りないものがないか調べます。何も変えません")
        self._hear = _button("聞こえ方を確かめる", lambda: self.wanted.emit("hear"))
        self._hear.setToolTip("呼びかけと拍手が聞こえるか、一緒に確かめます")
        self._stop = _button("中止", self.stopped.emit)
        self._leave = _button("JARVIS を起動", self.left.emit)
        self._go = [self._install, self._check, self._hear]
        buttons = QHBoxLayout()
        for button in (*self._go, self._stop):
            buttons.addWidget(button)
        buttons.addStretch()
        buttons.addWidget(self._leave)

        self.report = Report()
        column = QVBoxLayout(self)
        column.setContentsMargins(26, 18, 26, 16)
        column.setSpacing(10)
        column.addWidget(title)
        column.addWidget(about)
        column.addWidget(self._form)
        column.addLayout(buttons)
        column.addWidget(self.report, 1)
        self.work(False)

    @property
    def place(self) -> str:
        """The folder the user wants; empty for the usual ones."""
        return self._place

    @property
    def model(self) -> str:
        return str(self._model.currentData())

    @property
    def tidy(self) -> bool:
        """Whether nothing may stay behind in the folders that were used before."""
        return self._tidy.isChecked()

    @property
    def changed(self) -> bool:
        """Whether something was chosen for which the setup has to run."""
        return self._place != self._config.models_path or self.model != self._config.expert.model

    @property
    def wants_icon(self) -> bool:
        return self._icon.isChecked()

    @property
    def wants_autostart(self) -> bool:
        return self._autostart.isChecked()

    def show_config(self, config: Config, *, icon: bool, autostart: bool) -> None:
        self._config = config
        usual = Config().folders
        self._usual = f"いつもの場所（{usual.usual_models} と {usual.speech.parent}）"
        fill_models(self._model, config.expert.model)
        self._icon.setChecked(icon)
        self._autostart.setChecked(autostart)
        self.put_into(config.models_path)

    def is_done(self, config: Config) -> None:
        """What was chosen here is how it is now."""
        self._config = config
        self.put_into(config.models_path)

    def show_gpu(self, gpu: Gpu | None, *, choose: bool) -> None:
        """`choose`: nothing has been fetched yet, so the model that suits this computer can be picked."""
        if not gpu:
            self._gpu.setText("NVIDIA の GPU が見つかりません。動きますが、本格的な答えが遅くなります。")
            return
        self._gpu.setText(f"このパソコンの GPU: {gpu.name}（VRAM {gpu.total / 1024:.0f} GB）")
        in_time = self._form.isEnabled()
        if choose and in_time and self.model == _BIG and gpu.total < _BIG_NEEDS:
            self._model.setCurrentIndex(self._model.findData(_SMALLER))
            self.put_into(self._place)

    def put_into(self, place: str) -> None:
        self._place = place
        self._shown_place.setText(place or self._usual)
        self._shown_place.setCursorPosition(0)
        folder = settings.home() / place if place else Config().folders.usual_models
        expert = replace(self._config.expert, model=self.model)
        chosen = replace(self._config, models_path=place, expert=expert)
        warning = install.trouble(folder, needs_room=not install.all_there(chosen))
        # An Ollama that is there already stays where it is.
        ollama = "Ollama、" if place and not services.ollama_program(self._config) else ""
        self._room.setText(
            warning or f"AI モデル、{ollama}音声認識、声が入ります。空き: {_free(folder):,.0f} GB"
        )
        self._room.setStyleSheet(f"color: {AMBER if warning else DIM}")
        self._reset.setEnabled(bool(place))
        size = moving.size_of(install.to_carry(chosen, self._config.models_path))
        self._carried.setText(
            f"前の場所にあるファイル（{size / 1e9:.1f} GB）は、ダウンロードし直さずに移します。"
        )
        for part in (self._carried, self._tidy):
            part.setVisible(size > 0)

    def work(self, now: bool, *, back: bool = False) -> None:
        """Shows whether something is being done. `back`: JARVIS runs, so the way out only leads back."""
        self._form.setEnabled(not now)
        for button in self._go:
            button.setVisible(not now)
        self._stop.setVisible(now)
        self._stop.setEnabled(True)
        self._leave.setVisible(not now)
        self._leave.setText("戻る" if back else "JARVIS を起動")

    def is_stopping(self) -> None:
        self._stop.setEnabled(False)

    def _ask_for_place(self) -> None:
        begin = self._place or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "大きいファイルの置き場所", begin)
        if chosen:
            folder = Path(chosen)
            # Straight on a drive nobody would know whose folders they are.
            self.put_into(str(folder / "jarvis-models" if folder == Path(folder.anchor) else folder))


def fill_models(box: QComboBox, current: str, others: tuple[str, ...] = ()) -> None:
    """Offers the models that are known to suit JARVIS, and the one that is in use."""
    box.clear()
    for name in dict.fromkeys((*MODELS, *others, current)):
        box.addItem(MODELS.get(name, name), name)
    box.setCurrentIndex(box.findData(current))


def _free(folder: Path) -> float:
    there = next((p for p in (folder, *folder.parents) if p.is_dir()), None)
    return shutil.disk_usage(there).free / 1e9 if there else 0


def _dim(text: str) -> QLabel:
    label = QLabel(text)
    label.setProperty("kind", "dim")
    label.setWordWrap(True)
    return label


def _button(text: str, action: object) -> QPushButton:
    button = QPushButton(text)
    button.clicked.connect(action)
    return button
