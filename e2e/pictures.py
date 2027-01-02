"""Takes the pictures in the README, with the real window and stand-ins for the AI models.

uv run python e2e/pictures.py docs/images
"""

import asyncio
import os
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parents[1] / "tests"))
if sys.platform != "win32":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Sharp on every screen
os.environ.setdefault("QT_SCALE_FACTOR", "2")

from a_home import HomeAssistant
from conftest import Cloud, StubServer, events
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from jarvis import config, install, system, team
from jarvis.core.cloud import GROQ
from jarvis.core.events import MicrophoneTurned, Talking
from jarvis.home import sign_in
from jarvis.memory.notes import Kind, Notes, Source
from jarvis.pc.machine import Machine, Snapshot
from jarvis.pc.state import GIB, Disk, Program
from jarvis.store import open_store
from jarvis.system import GpuLoad, Load
from jarvis.tell import Teller
from jarvis.window import desktop, look, views
from jarvis.window.main import Window

_CODE = """`csv` を使うと、1 行ずつ読み込めます。
```python
import csv

with open("data.csv", encoding="utf-8") as file:
    for row in csv.DictReader(file):
        print(row["名前"], row["金額"])
```
1 行目を見出しとして使います。文字化けするときは、`encoding` を `cp932` に変えてください。"""
_ANSWERS = {
    "コード": _CODE,
}

_KNOWN = (
    ("「ボス」と呼ぶ", Kind.HOW, Source.SAID),
    ("結論から先に話す", Kind.HOW, Source.SAID),
    ("妹の誕生日は5月3日", Kind.FACT, Source.SAID),
    ("コーヒーはブラックで飲む", Kind.FACT, Source.LEARNED),
    ("毎週木曜日の夜は、近所の体育館でバドミントンをしている", Kind.FACT, Source.LEARNED),
)
_PLANNED = (
    "パスタのタイマーを9分",
    "平日の7時に起こして",
    "玄関のドアが開いたら教えて",
    "毎晩11時にリビングの電気を消して",
)
_COMPUTER = Snapshot(
    Load(12.4, 14 * 1024, 32 * 1024, GpuLoad("NVIDIA GeForce RTX 3060", 38, 8600, 12288, 52)),
    [Disk("C:", 953 * GIB, 412 * GIB), Disk("D:", 1863 * GIB, 1207 * GIB)],
    None,
    [
        Program("Google Chrome", 4.2, int(2.9 * GIB), 31),
        Program("Visual Studio Code", 2.1, int(1.4 * GIB), 14),
        Program("Ollama", 1.2, int(1.1 * GIB), 2),
        Program("Discord", 0.8, int(0.6 * GIB), 6),
        Program("Spotify", 0.4, int(0.5 * GIB), 5),
    ],
    19_230,
    [],
)


def chat(request: dict[str, Any]) -> Any:
    if not request["messages"]:
        return {"done": True, "done_reason": "load"}
    asked = request["messages"][-1]["content"]
    answer = next((a for about, a in _ANSWERS.items() if about in asked), "@")
    if request["model"] == "small":
        answer = "@"
    return [{"message": {"content": answer}, "done": False}, {"message": {"content": ""}, "done": True}]


async def set_up(config: config.Config, tell: Teller, **how: object) -> bool:
    """As it looks in the middle of a setup"""
    tell.step(1, 4, "音声認識のモデル")
    with tell.progress("encoder-epoch-99-avg-1.int8.onnx") as progress:
        progress(1, 1)
    tell.step(2, 4, "Ollama（AI モデルの実行）")
    with tell.progress("Ollama", "%") as progress:
        progress(1, 1)
    tell.step(3, 4, "AI のモデル")
    with tell.progress("gemma4:12b-it-qat") as progress:
        progress(3_118_000_000, 7_151_000_000)
        await asyncio.sleep(1000)
    return True


class Photographer:
    def __init__(self, app: QApplication, folder: Path) -> None:
        self._app, self._folder = app, folder

    def wait(self, what: Callable[[], object], seconds: float = 20) -> None:
        ends = time.monotonic() + seconds
        while not what():
            assert time.monotonic() < ends, "it does not happen"
            self._app.processEvents()
            time.sleep(0.005)

    def rest(self, seconds: float) -> None:
        ends = time.monotonic() + seconds
        self.wait(lambda: time.monotonic() > ends, seconds + 5)

    def take(self, name: str, widget: QWidget) -> None:
        self.rest(0.4)
        picture = widget.grab()
        picture.save(str(self._folder / f"{name}.png"))
        print(name, f"{picture.width()} x {picture.height()}")


def main() -> None:
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    home = Path(tempfile.mkdtemp())
    os.environ |= {"JARVIS_HOME": str(home), "HOME_ASSISTANT_TOKEN": HomeAssistant.KEY}
    stub = StubServer()
    stub.routes |= {
        "GET /api/version": lambda query: {"version": "0.40.26"},
        "GET /api/ps": lambda query: {"models": []},
        "GET /api/tags": lambda query: {"models": []},
        "POST /api/chat": chat,
        "POST /api/show": lambda request: {},
    }
    with HomeAssistant().beside() as house:
        (home / "config.toml").write_text(
            f'ollama_url = "{stub.url}"\n[quick]\nmodel = "small"\n[voice]\nurl = "http://127.0.0.1:9"\n'
            f'[home]\nurl = "{house.url}"\nroom = "リビング"\n',
            encoding="utf-8",
        )
        store = open_store(home / "data" / "jarvis.db")
        for text, kind, source in _KNOWN:
            Notes(store).add(text, kind, source, shared=False)
        store.close()
        app = QApplication([])
        app.setQuitOnLastWindowClosed(False)
        look.dress(app)
        play_the_rest()
        window = Window(config.load(), voice=False)
        # A window with a frame can't be bigger than the screen.
        window.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        window.resize(1000, 700)
        window.show()
        camera = Photographer(app, folder)
        setting_up(camera, window)
        talking(camera, window, stub)
        other_pages(camera, window)
        settings(camera, window)
        window.close()
        camera.wait(lambda: window._gone)
    stub.close()


def play_the_rest() -> None:
    """What is not here: the files to install, the GPU, and what goes on in the computer."""
    install.missing = lambda config: True
    install.trouble = lambda place, *, needs_room=True: ""
    install.install = set_up  # type: ignore[assignment]
    desktop.make_icon = lambda: None
    system.gpu = lambda: system.Gpu("NVIDIA GeForce RTX 3060", "591.86", 12288, 600)
    sign_in._USUAL = ()  # type: ignore[assignment]
    Machine.snapshot = lambda self: _COMPUTER  # type: ignore[method-assign]
    Machine.network = (  # type: ignore[method-assign]
        lambda self: "Wi-Fi「home」でインターネットにつながっています。反応は12ミリ秒で、問題ありません。"
    )


def setting_up(camera: Photographer, window: Window) -> None:
    window.begin()
    page = window._page
    camera.rest(0.3)
    page.put_into(r"D:\jarvis-models")
    page._room.setText("AI モデル、Ollama、音声認識、声が入ります。空き: 412 GB")
    page._install.click()
    camera.wait(lambda: window._job is not None)
    camera.take("setup", window)
    window._stop_work()
    camera.wait(lambda: window._job is None)


def talking(camera: Photographer, window: Window, stub: StubServer) -> None:
    cloud = Cloud(stub)
    page = {"url_citation": {"url": "https://example.com/tokyo", "title": "東京の天気"}}
    cloud.answers(
        GROQ,
        events(
            {"choices": [{"delta": {"annotations": [page]}}]},
            "今日の東京は晴れで、最高気温は 12 度の予想です。夜は冷えるので、上着があると安心です。",
        ),
    )

    async def connect(at_end: object, config: object) -> object:
        return cloud.services

    team.connect = connect  # type: ignore[assignment]
    window.start_jarvis()
    camera.wait(lambda: window._side._ready and window._views.home._tiles)
    for text, answered in (
        ("今日の東京の天気を教えて", "東京の天気"),
        ("リビングの電気を消して", "消しました"),
    ):
        window._send(text)
        camera.wait(lambda answered=answered: answered in seen(window))  # type: ignore[misc]
    window._show(MicrophoneTurned("open"))
    window._show(Talking(True))
    for level in (-30, -18, -26, -14, -35, -20, -16, -28, -12, -24, -19, -31) * 3:
        window._side._levels.stop()
        window._side.orb.hear((level + 42) / 32)
        camera.rest(0.05)
    camera.take("conversation", window)
    window._show(Talking(False))
    window._send("PythonでCSVを読み込むコードを書いて")
    camera.wait(lambda: "cp932" in seen(window))
    window._show(MicrophoneTurned("standby"))
    window._side.orb.hear(0)
    camera.take("program", window)


def other_pages(camera: Photographer, window: Window) -> None:
    def go_to(view: int) -> None:
        window._views.tabs.button(view).click()
        camera.rest(0.4)

    go_to(views.HOME)
    camera.take("home", window)
    go_to(views.COMPUTER)
    computer = window._views.computer
    camera.wait(lambda: computer._all.isVisible())
    computer._ask.click()
    camera.wait(lambda: computer._ask.isEnabled())
    camera.take("computer", window)
    go_to(views.LATER)
    later = window._views.later
    for text in _PLANNED:
        later._entry.setText(text)
        later._add.click()
        camera.wait(lambda: later._add.isEnabled() and not later._entry.text())
    camera.take("later", window)
    go_to(views.MEMORY)
    camera.take("memory", window)
    go_to(views.CHAT)


def settings(camera: Photographer, window: Window) -> None:
    window.open_settings("声")
    dialog = window._dialog
    assert dialog
    dialog.setWindowFlag(Qt.WindowType.FramelessWindowHint)
    dialog.resize(640, 600)
    dialog.show()
    camera.take("voice", dialog)
    window.open_settings("クラウド")
    camera.take("cloud", dialog)
    window.open_settings("許可")
    camera.take("allow", dialog)
    dialog.reject()


def seen(window: Window) -> str:
    last = window._chat._bubbles[-1]
    return " ".join(part.toPlainText() for part in last._parts if hasattr(part, "toPlainText"))


if __name__ == "__main__":
    main()
