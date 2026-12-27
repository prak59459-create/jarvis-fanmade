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

from conftest import Cloud, StubServer, events
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from jarvis import config, install, system, team
from jarvis.core.cloud import GROQ
from jarvis.core.events import MicrophoneTurned, Talking
from jarvis.tell import Finding, Teller
from jarvis.window import desktop, look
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
    "富士山": "富士山の高さは 3776 メートルです。日本でいちばん高い山で、静岡県と山梨県にまたがっています。",
    "コード": _CODE,
}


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


async def check(config: config.Config, tell: Teller) -> bool:
    tell.show([Finding("GPU", True, "NVIDIA GeForce RTX 3060 / VRAM 12288 MiB / ドライバ 591.86")])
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
    os.environ["JARVIS_HOME"] = str(home)
    stub = StubServer()
    stub.routes |= {
        "GET /api/version": lambda query: {"version": "0.40.26"},
        "GET /api/ps": lambda query: {"models": []},
        "GET /api/tags": lambda query: {"models": []},
        "POST /api/chat": chat,
        "POST /api/show": lambda request: {},
    }
    (home / "config.toml").write_text(
        f'ollama_url = "{stub.url}"\n[quick]\nmodel = "small"\n[voice]\nurl = "http://127.0.0.1:9"\n',
        encoding="utf-8",
    )
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    look.dress(app)
    camera = Photographer(app, folder)
    install.missing = lambda config: True
    install.trouble = lambda place: ""
    install.install = set_up  # type: ignore[assignment]
    desktop.make_icon = lambda: None
    system.gpu = lambda: system.Gpu("NVIDIA GeForce RTX 3060", "591.86", 12288, 600)

    window = Window(config.load(), voice=False)
    # A window with a frame can't be bigger than the screen.
    window.setWindowFlag(Qt.WindowType.FramelessWindowHint)
    window.resize(1000, 700)
    window.show()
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

    cloud = Cloud(stub)
    page_ = {"url_citation": {"url": "https://example.com/tokyo", "title": "東京の天気"}}
    cloud.answers(
        GROQ,
        events(
            {"choices": [{"delta": {"annotations": [page_]}}]},
            "今日の東京は晴れで、最高気温は 12 度の予想です。夜は冷えるので、上着があると安心です。",
        ),
    )

    async def connect(at_end: object, config: object) -> object:
        return cloud.services

    team.connect = connect  # type: ignore[assignment]
    window.start_jarvis()
    camera.wait(lambda: window._side._ready)
    for text, answered in (
        ("富士山の高さを教えて", "またがっています。"),
        ("今日の東京の天気を教えて", "東京の天気"),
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
    camera.take("program", window)
    window.open_settings("声")
    dialog = window._dialog
    assert dialog
    dialog.setWindowFlag(Qt.WindowType.FramelessWindowHint)
    dialog.resize(640, 600)
    dialog.show()
    camera.take("voice", dialog)
    window.open_settings("クラウド")
    camera.take("cloud", dialog)
    dialog.reject()
    window.close()
    camera.wait(lambda: window._gone)
    stub.close()


def seen(window: Window) -> str:
    last = window._chat._bubbles[-1]
    return " ".join(part.toPlainText() for part in last._parts if hasattr(part, "toPlainText"))


if __name__ == "__main__":
    main()
