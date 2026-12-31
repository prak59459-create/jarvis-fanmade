"""The window, used the way somebody uses it who sits in front of it. JARVIS itself is the real one."""

import asyncio
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import Desk, StubServer
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QTextDocument
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QToolButton,
    QWidget,
)
from test_ipad import unlocked
from test_moving import add
from websockets.asyncio.client import connect

from jarvis import autostart, config, firewall, install, keys, register, services, system
from jarvis.__main__ import main
from jarvis.config import Config
from jarvis.core.cloud import PROVIDERS
from jarvis.core.model import ModelError
from jarvis.tell import Finding, Teller
from jarvis.window import desktop, start
from jarvis.window.chat import Code, Entry, Words
from jarvis.window.ipad import Pairing
from jarvis.window.main import Window
from jarvis.window.options import Settings, Where
from jarvis.window.worker import Job, Worker

END = {"message": {"content": ""}, "done": True}

KEY = "gsk_secret"

type Open = Callable[..., Window]


def said(*pieces: str) -> list[dict[str, Any]]:
    return [*({"message": {"content": piece}, "done": False} for piece in pieces), END]


def chat(request: dict[str, Any]) -> Any:
    if not request["messages"]:
        return {"done": True, "done_reason": "load"}
    asked = request["messages"][-1]["content"]
    if request["model"] == "small":
        return said("@")
    if "コード" in asked:
        return said("こう書きます。\n```python\nfor n in range(3):\n", "    print(n)\n```\n**以上**です。")
    return [0.3, *said("391", "です。")]


@pytest.fixture
def ollama(stub: StubServer, home: Path) -> StubServer:
    stub.routes |= {
        "GET /api/version": lambda query: {"version": "0.40.26"},
        "GET /api/ps": lambda query: {"models": []},
        "GET /api/tags": lambda query: {"models": [{"name": n} for n in ("small", "big", "other")]},
        "POST /api/chat": chat,
        "POST /api/show": lambda request: {},
    }
    (home / "config.toml").write_text(
        f'ollama_url = "{stub.url}"\n[quick]\nmodel = "small"\ntimeout = 10\n[expert]\nmodel = "big"\n'
        '[voice]\nurl = "http://127.0.0.1:9"\n',
        encoding="utf-8",
    )
    return stub


@pytest.fixture
def open_window(desk: Desk, home: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Open]:
    """Nothing is missing on this computer, unless a test says so."""
    windows: list[Window] = []
    monkeypatch.setattr(install, "missing", lambda config: False)
    monkeypatch.setattr(system, "gpu", lambda: system.Gpu("GeForce", "1", 8192, 0))
    monkeypatch.setattr(autostart, "current", lambda: "")
    monkeypatch.setattr(desktop, "make_icon", lambda: None)

    def begin(**how: Any) -> Window:
        window = Window(config.load(), voice=False)
        windows.append(window)
        window.show()
        window.begin(**how)
        return window

    yield begin
    for window in windows:
        window.close()
        desk.wait(lambda window=window: window._gone)  # type: ignore[misc]


def bubbles(window: Window) -> list[tuple[str, str]]:
    """Everything in the conversation: what kind it is, and what stands in it."""
    found = []
    for bubble in window._chat._bubbles:
        texts = [
            part.toPlainText() if isinstance(part, Words) else part._text.toPlainText()
            for part in bubble._parts
        ]
        found.append((str(bubble.property("kind")), "\n".join(texts)))
    return found


def last(window: Window) -> tuple[str, str]:
    return (bubbles(window) or [("", "")])[-1]


def report(window: Window) -> str:
    lines = []
    for label in window._page.report.findChildren(QLabel):
        document = QTextDocument()
        document.setHtml(label.text())
        lines.append(document.toPlainText().replace("\\xa0", " "))
    return "\n".join(lines)


def write(window: Window, text: str) -> None:
    entry = window._entry
    entry.setFocus()
    entry.insertPlainText(text)
    QTest.keyClick(entry, Qt.Key.Key_Return)


def is_ready(window: Window) -> Callable[[], bool]:
    return lambda: window._side._ready


# The conversation


def test_a_conversation(desk: Desk, ollama: StubServer, open_window: Open) -> None:
    window = open_window()
    assert window._side._state.text() == "起動しています"
    desk.wait(is_ready(window))
    assert window._side._state.text() == "待機中"
    write(window, "おはよう")
    write(window, "17かける23は？")
    desk.wait(lambda: window._side._state.text() == "考えています")
    assert window._side._halt.isEnabled()
    desk.wait(lambda: ("jarvis", "391です。") in bubbles(window))
    assert bubbles(window) == [
        ("jarvis", "起動しました。ご用件をどうぞ。"),
        ("user", "おはよう"),
        ("jarvis", "おはようございます。"),
        ("user", "17かける23は？"),
        ("jarvis", "計算します。"),
        ("jarvis", "391です。"),
    ]
    desk.wait(lambda: window._side._state.text() == "待機中")
    assert not window._side._halt.isEnabled()

    window.close()
    desk.wait(lambda: window._gone)
    freed = [r["model"] for path, r in ollama.requests if path == "/api/chat" and r["keep_alive"] == 0]
    assert freed == ["small", "big"]


def test_nothing_goes_wrong_before_jarvis_is_ready(
    desk: Desk, ollama: StubServer, open_window: Open, caplog: pytest.LogCaptureFixture
) -> None:
    version = ollama.routes["GET /api/version"]

    def slowly(query: Any) -> Any:
        time.sleep(0.3)
        return version(query)

    ollama.routes["GET /api/version"] = slowly
    window = open_window()
    assert not window._who.isEnabled()
    window._side.quiet.emit()
    window.open_settings("声")
    dialog = settings(window)
    button(dialog, "聞いてみる").click()
    desk.wait(dialog._tried.text)
    assert dialog._tried.text() == "いまは声を出せません。"
    assert not window._side._ready
    dialog.reject()
    desk.wait(is_ready(window))
    assert window._who.isEnabled()
    assert not [record for record in caplog.records if record.name == "asyncio"]


def test_a_program_can_be_copied(desk: Desk, ollama: StubServer, open_window: Open) -> None:
    window = open_window()
    write(window, "数を数えるコードを書いて")
    desk.wait(lambda: last(window)[1].endswith("以上です。"))
    assert last(window)[1] == "こう書きます。\nfor n in range(3):\n    print(n)\n以上です。"
    (code,) = [part for part in window._chat._bubbles[-1]._parts if isinstance(part, Code)]
    code._copy.click()
    assert QApplication.clipboard().text() == "for n in range(3):\n    print(n)"


def test_what_can_be_typed_besides(desk: Desk, ollama: StubServer, open_window: Open) -> None:
    window = open_window()
    desk.wait(is_ready(window))
    write(window, "/usage")
    desk.wait(lambda: last(window)[0] == "note")
    assert last(window)[1].startswith("今日クラウドの AI に送った回数: Groq 0 回")
    write(window, "/x")
    desk.wait(lambda: "/quit" in last(window)[1])
    write(window, "/quit")
    desk.wait(lambda: window._gone)
    assert not window.isVisible()


def test_the_menu(desk: Desk, ollama: StubServer, open_window: Open, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[QUrl] = []
    monkeypatch.setattr("jarvis.window.main.QDesktopServices.openUrl", opened.append)
    window = open_window()
    desk.wait(is_ready(window))
    (menu,) = [b.menu() for b in window.findChildren(QToolButton) if b.text().startswith("メニュー")]
    choose = {action.text(): action.trigger for action in menu.actions()}
    choose["設定…"]()
    assert window._dialog and window._dialog.isVisible()
    window._dialog.reject()
    choose["準備と点検…"]()
    assert window._pages.currentIndex() == 1
    window._page._leave.click()
    assert window._pages.currentIndex() == 0
    choose["クラウドの AI を使った回数"]()
    desk.wait(lambda: last(window)[1].startswith("今日クラウドの AI に送った回数"))
    choose["使い方"]()
    assert [url.host() for url in opened] == ["github.com"]
    choose["終了"]()
    desk.wait(lambda: window._gone)


def test_whoever_answers_first_is_remembered(
    desk: Desk, ollama: StubServer, open_window: Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(keys, "find", lambda provider: "key" if provider.id == "groq" else None)
    window = open_window()
    desk.wait(is_ready(window))
    names = [action.text() for action in window._who.menu().actions()]
    assert names == ["手元のモデル（big）", "クラウドの AI（自動で選ぶ）", "Groq"]
    window._who.menu().actions()[2].trigger()
    desk.wait(lambda: window._who.text().startswith("答える AI: Groq"))
    assert config.load().cloud.first == "groq"
    window._choose("gemini")
    desk.wait(lambda: last(window)[0] == "problem")
    assert window._who.text().startswith("答える AI: Groq")
    assert config.load().cloud.first == "groq"


def test_a_question_can_be_answered_at_a_click(
    desk: Desk, ollama: StubServer, open_window: Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(keys, "find", lambda provider: "key" if provider.id == "groq" else None)
    ollama.routes["POST /api/chat"] = lambda request: (
        (500, {"error": "it does not work"}) if request["messages"] else {"done": True}
    )
    window = open_window()
    desk.wait(is_ready(window))
    assert not window._yes_or_no.isVisible()
    write(window, "空はなぜ青いの？")
    desk.wait(window._yes_or_no.isVisible)
    assert last(window)[1].endswith("グロックに聞いてもよろしいですか。")
    button(window, "いいえ").click()
    assert not window._yes_or_no.isVisible()
    desk.wait(lambda: ("user", "いいえ") in bubbles(window))
    desk.wait(lambda: last(window)[0] == "jarvis")
    assert not window._yes_or_no.isVisible()


def test_a_jarvis_that_breaks_can_be_started_again(
    desk: Desk, ollama: StubServer, open_window: Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(config: Config) -> object:
        raise RuntimeError("no team")

    with monkeypatch.context() as patch:
        patch.setattr("jarvis.team.services", broken)
        window = open_window()
        desk.wait(lambda: len(bubbles(window)) == 2)
    assert bubbles(window)[0] == (
        "problem",
        "JARVIS が止まりました: no team\n詳しくは data/logs/jarvis.log にあります。",
    )
    assert window._side._state.text() == "止まっています"
    window._follow("jarvis:again")
    desk.wait(is_ready(window))


def test_whoever_types_talks_to_jarvis(desk: Desk, ollama: StubServer, open_window: Open) -> None:
    window = open_window()
    desk.wait(is_ready(window))
    window._chat._bubbles[0]._parts[0].setFocus()
    QTest.keyClicks(window._chat._bubbles[0]._parts[0], "abc")
    assert window._entry.toPlainText() == "abc"


def test_the_entry(desk: Desk) -> None:
    entry = Entry()
    sent: list[str] = []
    entry.sent.connect(sent.append)
    entry.resize(300, 50)
    entry.show()
    low = entry.height()
    QTest.keyClick(entry, Qt.Key.Key_Return)
    QTest.keyClicks(entry, "a")
    QTest.keyClick(entry, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    QTest.keyClicks(entry, "b")
    assert entry.height() > low
    QTest.keyClick(entry, Qt.Key.Key_Enter, Qt.KeyboardModifier.KeypadModifier)
    assert sent == ["a\nb"]
    assert (entry.toPlainText(), entry.height()) == ("", low)
    QTest.keyClick(entry, Qt.Key.Key_Up)
    assert entry.toPlainText() == "a\nb"


# The setup


def test_the_setup(
    desk: Desk, ollama: StubServer, open_window: Open, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    done: list[Config] = []
    go_on = asyncio.Event()

    async def fetch(config: Config, tell: Teller, *, tidy: bool) -> bool:
        done.append(config)
        tell.step(1, 1, "AI のモデル")
        with tell.progress("Gemma") as progress:
            progress(3_100_000_000, 7_200_000_000)
            await go_on.wait()
        tell.show([Finding("GPU", False, "なし", "「準備と点検」（setup.bat）で直す", needed=False)])
        tell.say("\nすべてそろっています。")
        return True

    monkeypatch.setattr(install, "missing", lambda config: not go_on.is_set())
    monkeypatch.setattr(install, "install", fetch)
    monkeypatch.setattr(services, "ollama_program", lambda config: None)
    window = open_window()
    page = window._page
    assert window._pages.currentIndex() == 1
    desk.wait(lambda: "GeForce（VRAM 8 GB）" in page._gpu.text())

    # The user takes another drive, and the model that fits into the GPU.
    page.put_into(str(home / "大きい ファイル"))
    assert page._room.text().startswith("AI モデル、Ollama、音声認識、声が入ります。")
    page._model.setCurrentIndex(page._model.findData("qwen3.5:9b"))
    page._install.click()
    desk.wait(lambda: "3,100 / 7,200 MB" in report(window))
    assert page._stop.isVisible() and not page._install.isVisible()
    window._worker.do(go_on.set)
    desk.wait(lambda: "すべてそろっています。" in report(window))
    (chosen,) = done
    assert chosen.folders.usual_models == home / "大きい ファイル" / "ollama"
    assert chosen.expert.model == "qwen3.5:9b"
    assert config.load() == chosen
    assert "1/1  AI のモデル" in report(window)
    assert "「準備を始める」で直す" in report(window)
    # The last line is there a moment before the work is over.
    desk.wait(lambda: page._install.isVisible())
    assert not page.changed

    # An Ollama that is there already does not move.
    monkeypatch.setattr(services, "ollama_program", lambda config: "ollama")
    page.put_into(str(home / "another"))
    assert page._room.text().startswith("AI モデル、音声認識、声が入ります。")
    page.put_into(chosen.models_path)

    page._leave.click()
    desk.wait(is_ready(window))
    assert window._pages.currentIndex() == 0


def test_what_comes_along_depends_on_the_model(
    desk: Desk, ollama: StubServer, open_window: Open, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OLLAMA_MODELS", str(home / "usual"))
    add(config.load().folders, "manifests/registry.ollama.ai/library/big/latest", "big")
    page = open_window(prepare=True)._page
    assert not page._carried.isVisible() and not page._tidy.isVisible()
    page.put_into(str(home / "x"))
    assert page._carried.isVisible() and page._tidy.isVisible()
    # The one above it in the list has to be fetched.
    QTest.keyClick(page._model, Qt.Key.Key_Up)
    assert page.model == "qwen3.5:9b"
    assert not page._carried.isVisible() and not page._tidy.isVisible()


def test_the_setup_can_be_stopped(
    desk: Desk, ollama: StubServer, open_window: Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def forever(config: Config, tell: Teller) -> bool:
        tell.ask("待ってください")
        await asyncio.sleep(1000)
        return True

    monkeypatch.setattr("jarvis.window.main.doctor", forever)
    window = open_window(prepare=True)
    window._page._check.click()
    desk.wait(lambda: "待ってください" in report(window))
    window._page._stop.click()
    desk.wait(lambda: "中止しました。" in report(window))
    assert window._page._check.isVisible()


def test_nothing_begins_that_was_stopped_before(
    desk: Desk, ollama: StubServer, open_window: Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def check(config: Config, tell: Teller) -> bool:
        raise AssertionError("it was not wanted any more")

    monkeypatch.setattr("jarvis.window.main.doctor", check)
    window = open_window()
    desk.wait(is_ready(window))
    window._prepare()
    window._page._check.click()
    window._page._stop.click()
    # JARVIS was on its way out already, and can be started again.
    desk.wait(lambda: window._page._check.isVisible())
    assert window._app is None
    assert "中止しました。" in report(window)
    window._page._leave.click()
    desk.wait(is_ready(window))


def test_a_job_that_is_stopped_twice_still_cleans_up(desk: Desk) -> None:
    steps: list[str] = []
    ended: list[Job] = []

    async def work() -> None:
        try:
            steps.append("begins")
            await asyncio.sleep(1000)
        finally:
            await asyncio.sleep(0.05)
            steps.append("has cleaned up")

    worker = Worker()
    job = Job(worker, work(), ended.append)
    desk.wait(lambda: steps)
    job.stop()
    desk.rest(0.02)
    job.stop()
    desk.wait(lambda: ended)
    worker.close()
    assert steps == ["begins", "has cleaned up"]


def test_the_settings_do_not_disturb_the_check(
    desk: Desk, ollama: StubServer, open_window: Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    go_on = asyncio.Event()

    async def check(config: Config, tell: Teller) -> bool:
        with tell.progress("調べる") as progress:
            await go_on.wait()
            progress(1, 1)
        return True

    monkeypatch.setattr("jarvis.window.main.doctor", check)
    window = open_window(prepare=True)
    window._page._check.click()
    desk.wait(lambda: "調べる" in report(window))
    window._follow("jarvis:settings/声")
    button(settings(window), "「準備と点検」で変える…").click()
    assert window._page._stop.isVisible()
    window._worker.do(go_on.set)
    desk.wait(lambda: "完了" in report(window))


def test_what_goes_wrong_in_the_setup_is_shown(
    desk: Desk, ollama: StubServer, open_window: Open, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(config: Config, tell: Teller) -> bool:
        raise OSError("壊れています")

    monkeypatch.setattr("jarvis.window.main.try_out", broken)
    window = open_window(prepare=True)
    window._page._hear.click()
    desk.wait(lambda: "止まりました: 壊れています" in report(window))

    # A config.toml that the program can't change is left to the user.
    file = home / "config.toml"
    text = 'models_path = """\n"""\n' + file.read_text(encoding="utf-8")
    file.write_text(text, encoding="utf-8")
    window._page.put_into(str(home / "x"))
    window._page._install.click()
    assert "ファイルを直接直してください" in report(window)
    assert file.read_text(encoding="utf-8") == text


def test_jarvis_makes_way_for_the_check_and_comes_back(
    desk: Desk, ollama: StubServer, open_window: Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def check(config: Config, tell: Teller) -> bool:
        assert window._app is None
        tell.say("調べました。")
        return True

    monkeypatch.setattr("jarvis.window.main.doctor", check)
    window = open_window()
    desk.wait(is_ready(window))
    first = window._app
    window._prepare()
    assert window._page._leave.text() == "戻る"
    window._page._leave.click()
    assert (window._pages.currentIndex(), window._app) == (0, first)

    window._prepare()
    window._page._check.click()
    desk.wait(lambda: "調べました。" in report(window) and window._page._leave.isVisible())
    assert window._page._leave.text() == "JARVIS を起動"
    window._page._leave.click()
    desk.wait(is_ready(window))


def test_a_choice_without_a_setup_is_not_lost_silently(
    desk: Desk, ollama: StubServer, open_window: Open, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = open_window(prepare=True)
    window._page.put_into(str(home / "x"))
    asked: list[str] = []

    def answer(box: QMessageBox) -> int:
        asked.append(box.text())
        box.buttons()[1].click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", answer)
    window._page._leave.click()
    assert asked == ["置き場所や AI モデルを変えるには、準備が必要です。"]
    desk.wait(is_ready(window))
    assert config.load().models_path == ""


# The settings


def settings(window: Window) -> Settings:
    assert window._dialog
    return window._dialog


def button(place: QWidget, text: str) -> QPushButton:
    (found,) = [b for b in place.findChildren(QPushButton) if b.text() == text]
    return found


def test_settings_that_are_closed_at_once(desk: Desk, ollama: StubServer, open_window: Open) -> None:
    models = ollama.routes["GET /api/tags"]

    def slowly(query: Any) -> Any:
        time.sleep(0.2)
        return models(query)

    window = open_window()
    desk.wait(is_ready(window))
    ollama.routes["GET /api/tags"] = slowly
    before = window._app
    window.open_settings()
    desk.rest(0.05)
    settings(window).reject()
    desk.rest(0.4)
    assert window._app is before


def test_a_changed_setting(desk: Desk, ollama: StubServer, open_window: Open) -> None:
    window = open_window()
    desk.wait(is_ready(window))
    before = window._app
    window.open_settings("AI")
    dialog = settings(window)
    assert dialog._tabs.currentIndex() == 3
    desk.wait(lambda: dialog._model.findData("other") >= 0)
    assert dialog._model.findData("small") < 0
    assert dialog.changes() == {}
    dialog.accept()
    desk.rest()
    assert window._app is before

    window.open_settings()
    dialog = settings(window)
    desk.wait(lambda: dialog._model.findData("other") >= 0)
    dialog._model.setCurrentIndex(dialog._model.findData("other"))
    dialog.accept()
    assert config.load().expert.model == "other"
    desk.wait(lambda: window._app not in (None, before) and window._side._ready)
    write(window, "17かける23は？")
    desk.wait(lambda: ("jarvis", "391です。") in bubbles(window))
    assert [r["model"] for path, r in ollama.requests if path == "/api/chat" and r["messages"]] == ["other"]


def test_a_model_that_has_to_be_fetched_first(desk: Desk, ollama: StubServer, open_window: Open) -> None:
    window = open_window()
    desk.wait(is_ready(window))
    window.open_settings()
    dialog = settings(window)
    desk.wait(lambda: dialog._model.findData("other") >= 0)
    dialog._model.setCurrentIndex(dialog._model.findData("qwen3.5:9b"))
    dialog.accept()
    assert window._pages.currentIndex() == 1
    assert "「準備を始める」を押してください" in report(window)
    assert window._page.model == "qwen3.5:9b"


def test_a_setting_that_is_not_possible(
    desk: Desk, ollama: StubServer, open_window: Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    told: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: told.append(text))
    window = open_window()
    window.open_settings()
    dialog = settings(window)
    monkeypatch.setattr(dialog, "changes", lambda: {"voice.speed": 9.0})
    dialog.accept()
    assert "voice.speed は 0.5 から 2 の間" in told[0]
    assert dialog.isVisible()
    dialog.reject()


def test_every_setting_in_the_window_can_be_written(
    desk: Desk, ollama: StubServer, open_window: Open, home: Path
) -> None:
    window = open_window()
    window.open_settings()
    dialog = settings(window)
    other = {
        "weather.place": "神奈川県 横浜市",
        "voice.speaker": "玄野武宏",
        "voice.style": "喜び",
        "voice.speed": 1.35,
        "voice.pitch": -0.05,
        "voice.intonation": 1.2,
        "voice.volume": 0.8,
        "voice.device": "USB",
        "mic.device": "ヘッドセット",
        "mic.sensitivity": 0.45,
        "mic.end_silence": 0.9,
        "mic.idle_after": 60.0,
        "mic.claps": False,
        "mic.clap_level": -25.0,
        "expert.model": "qwen3.5:9b",
        "expert.context": 16384,
        "expert.max_tokens": 2048,
        "expert.keep_loaded": False,
        "cloud.use": "auto",
        "cloud.first": "cloud",
        "cloud.daily_requests": 50,
        "cloud.monthly_dollars": 1.5,
    }
    assert set(dialog._fields) == set(other)
    for name, value in other.items():
        dialog._fields[name][1](value)
    assert dialog.changes() == other
    config.change(dialog.changes())
    assert {name: config.value_of(config.load(), name) for name in other} == other
    dialog.reject()


@pytest.fixture
def kept(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """The keys that are registered. At first there are none, and every service takes every key."""
    kept: dict[str, str] = {}
    monkeypatch.setattr(keys, "save", lambda provider, key: kept.update({provider.id: key}))
    monkeypatch.setattr(keys, "find", lambda provider: kept.get(provider.id))
    monkeypatch.setattr(keys, "forget", lambda provider: bool(kept.pop(provider.id, None)))
    monkeypatch.setattr(register, "check_key", lambda http, provider: asyncio.sleep(0))
    for provider in PROVIDERS.values():
        monkeypatch.delenv(provider.key_variable, raising=False)
    return kept


def key_field(dialog: Settings, service: str) -> tuple[QLineEdit, Callable[[], str]]:
    """Where a key is pasted, and what can be read around it."""
    (field,) = [f for f in dialog.findChildren(QLineEdit) if f.accessibleName() == f"{service} の APIキー"]
    row = field.parentWidget()
    assert row

    def seen() -> str:
        return " ".join(label.text() for label in row.findChildren(QLabel) if not label.isHidden())

    return field, seen


def test_a_key(desk: Desk, ollama: StubServer, open_window: Open, kept: dict[str, str]) -> None:
    window = open_window()
    desk.wait(is_ready(window))
    before = window._app
    window.open_settings("クラウド")
    dialog = settings(window)
    field, seen = key_field(dialog, "Groq")
    assert field.echoMode() is QLineEdit.EchoMode.Password
    row = field.parentWidget()
    assert row
    add, forget = button(row, "登録"), button(row, "消す")
    assert "APIキー: なし" in seen() and not forget.isEnabled()
    field.setText("two words")
    add.click()
    desk.wait(lambda: "APIキーではない文字" in seen())
    field.setText(KEY)
    add.click()
    desk.wait(lambda: "登録しました" in seen())
    assert kept == {"groq": KEY}
    assert field.text() == ""
    assert "APIキー: 登録済み" in seen()
    # Even if nothing else is saved, JARVIS has to know the key.
    dialog.reject()
    desk.wait(lambda: window._app not in (None, before) and window._side._ready)
    assert "Groq" in [action.text() for action in window._who.menu().actions()]


def test_a_key_that_is_only_pasted_is_not_lost(
    desk: Desk, ollama: StubServer, open_window: Open, kept: dict[str, str]
) -> None:
    window = open_window()
    desk.wait(is_ready(window))
    before = window._app
    window.open_settings()
    dialog = settings(window)
    for service in ("Groq", "Gemini"):
        key_field(dialog, service)[0].setText(KEY)
    button(dialog, "保存").click()
    desk.wait(lambda: window._dialog is None)
    assert kept == {"groq": KEY, "gemini": KEY}
    desk.wait(lambda: window._app not in (None, before) and window._side._ready)


def test_a_key_that_is_not_accepted_does_not_keep_anybody_from_saving(
    desk: Desk,
    ollama: StubServer,
    open_window: Open,
    kept: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def refuse(http: Any, provider: Any) -> None:
        raise ModelError("401")

    monkeypatch.setattr(register, "check_key", refuse)
    window = open_window()
    desk.wait(is_ready(window))
    window.open_settings()
    dialog = settings(window)
    field, seen = key_field(dialog, "OpenRouter")
    field.setText(KEY)
    dialog._fields["mic.claps"][1](False)
    button(dialog, "保存").click()
    assert "確かめています…" in seen()
    desk.wait(lambda: "このキーを受け付けませんでした" in seen())
    assert dialog.isVisible() and field.isVisible()
    # Enter means both: to register it, and to save. So it is tried once more.
    QTest.keyClick(field, Qt.Key.Key_Return)
    assert "確かめています…" in seen()
    desk.wait(lambda: "このキーを受け付けませんでした" in seen())
    assert dialog.isVisible()
    button(dialog, "保存").click()
    desk.wait(lambda: window._dialog is None)
    assert not kept
    assert not config.load().mic.claps


# The start


def test_a_window_that_does_not_open_says_why(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(**how: Any) -> int:
        raise RuntimeError("no picture")

    monkeypatch.setattr("jarvis.__main__._start_log", lambda: None)
    monkeypatch.setattr(start, "run", broken)
    monkeypatch.setattr(sys, "argv", ["jarvisw"])
    with pytest.raises(SystemExit) as end:
        main()
    assert str(end.value).startswith("画面を開けません: no picture")
    assert "RuntimeError: no picture" in caplog.text


_SECOND_START = """
from PySide6.QtCore import QCoreApplication
from jarvis.window import start
app = QCoreApplication([])
raise SystemExit(not start._ring("setup"))
"""


def test_a_second_start_brings_the_window_back(desk: Desk, ollama: StubServer, open_window: Open) -> None:
    window = open_window()
    bell = start.Bell()
    bell.rung.connect(window.come_forward)
    window.showMinimized()
    desk.rest()
    # It has to be another program: Windows holds the caller until it is heard, and Python all its threads.
    caller = subprocess.Popen([sys.executable, "-c", _SECOND_START])
    desk.wait(lambda: not window.isMinimized() and window._pages.currentIndex() == 1)
    assert caller.wait(10) == 0
    bell.close()
    assert not start._ring("show")


def test_a_mistake_in_the_settings(desk: Desk, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = home / "config.toml"
    file.write_text("[quick]\nthreads = 0\n", encoding="utf-8")
    seen: list[str] = []

    def answer(box: QMessageBox) -> int:
        seen.append(box.text())
        if len(seen) == 1:
            file.write_text("[quick]\nthreads = 2\n", encoding="utf-8")
        box.buttons()[[b.text() for b in box.buttons()].index("もう一度読む")].click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", answer)
    loaded = start._load()
    assert loaded and loaded.quick.threads == 2
    assert "quick.threads は 1 から 64" in seen[0]


# The iPad


@pytest.fixture
def codes(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Where Windows keeps them."""
    kept: dict[str, str] = {}
    monkeypatch.setattr(keys, "_read", kept.get)
    monkeypatch.setattr(keys, "_write", kept.__setitem__)
    return kept


def said_in(dialog: Pairing) -> str:
    return "\n".join(label.text() for label in dialog.findChildren(QLabel) if label.isVisible())


def test_an_ipad_is_connected(
    desk: Desk,
    ollama: StubServer,
    open_window: Open,
    codes: dict[str, str],
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    let_through: list[int] = []
    monkeypatch.setattr(firewall, "is_open", lambda port: port in let_through)
    monkeypatch.setattr(firewall, "open_up", let_through.append)
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    config.change({"ipad.port": port})
    window = open_window()
    desk.wait(is_ready(window))
    app = window._app
    assert not window._there.isVisible()

    window.open_pairing()
    dialog = window._pairing
    assert dialog
    assert "同じ Wi-Fi" in said_in(dialog)
    button(dialog, "つなげるようにする").click()
    desk.wait(lambda: dialog._pages.currentIndex() == 1)
    assert let_through == [port]
    assert config.load().ipad.use
    (code,) = codes.values()
    desk.wait(lambda: f"コード: {code[:5]}-{code[5:10]}" in said_in(dialog))
    assert "iPad を待っています" in said_in(dialog)
    assert dialog._picture._rows
    desk.rest()
    assert not dialog._allow.isVisible()

    async def come(code: str) -> None:
        async with connect(f"wss://127.0.0.1:{port}/", ssl=unlocked(code), proxy=None) as link:
            await link.wait_closed()

    def visit(code: str) -> Job:
        return Job(window._worker, come(code), lambda job: None)

    visits = [visit(code)]

    def is_there() -> bool:
        # The door may take a moment to open.
        if not visits[-1].running:
            visits.append(visit(code))
        return window._ipads > 0

    desk.wait(is_there)
    assert "iPad がつながっています" in said_in(dialog)
    assert window._there.isVisible()

    # With another code the iPad has to come in again.
    button(dialog, "コードを作り直す").click()
    desk.wait(lambda: not window._ipads)
    assert list(codes.values()) != [code]
    desk.wait(lambda: not visits[-1].running)
    again = visit(code)
    desk.wait(lambda: not again.running)
    assert again.error
    button(dialog, "つながないようにする").click()
    assert not config.load().ipad.use
    assert dialog._pages.currentIndex() == 0
    # JARVIS has gone on all the time.
    assert window._app is app
    dialog.reject()
    assert window._pairing is None


def test_a_firewall_that_stays_closed(
    desk: Desk,
    ollama: StubServer,
    open_window: Open,
    codes: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(port: int) -> None:
        raise firewall.NotOpened("許可していません。")

    monkeypatch.setattr(firewall, "is_open", lambda port: False)
    monkeypatch.setattr(firewall, "open_up", refuse)
    window = open_window()
    window.open_pairing()
    dialog = window._pairing
    assert dialog
    button(dialog, "つなげるようにする").click()
    desk.wait(lambda: "許可していません。" in said_in(dialog))
    # There may be another firewall, so the code is shown all the same.
    assert dialog._pages.currentIndex() == 1
    desk.wait(dialog._allow.isVisible)
    monkeypatch.setattr(firewall, "open_up", lambda port: None)
    dialog._allow.click()
    desk.wait(lambda: not dialog._allow.isVisible())
    dialog.reject()


def test_where_the_weather_is_wanted(desk: Desk) -> None:
    where = Where()
    assert where.name() == ""
    assert not where._town.isEnabled()
    where.choose("横浜")
    assert where._prefecture.currentText() == "神奈川県"
    assert where._town.currentText() == "横浜市"
    # It was written like that in config.toml, and nobody has changed it.
    assert where.name() == "横浜"
    where._town.setCurrentIndex(where._town.findText("鎌倉市"))
    assert where.name() == "神奈川県 鎌倉市"
    where._prefecture.setCurrentIndex(where._prefecture.findText("沖縄県"))
    assert where.name() == "沖縄県"
    where._prefecture.setCurrentIndex(0)
    assert where.name() == ""
