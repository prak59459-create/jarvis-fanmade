"""The dialog 「道具を足す」: programs of others are added in it, and the user says what they may do."""

import json
import sys
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

import pytest
from a_plug import Doorkeeper, at_an_address
from a_window import Open, answer, button, is_ready, last, seen, write
from conftest import Desk, StubServer
from PySide6.QtCore import QEvent, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit

from jarvis import config
from jarvis.core.hands import Leave
from jarvis.plugs import book
from jarvis.window import markup
from jarvis.window.main import Window
from jarvis.window.plugs import Plugging

HERE = [sys.executable, str(Path(__file__).with_name("a_plug.py"))]


@pytest.fixture
def window(desk: Desk, ollama: StubServer, open_window: Open, kept: dict[str, str]) -> Window:
    window: Window = open_window()
    desk.wait(is_ready(window))
    return window


def opened(window: Window) -> Plugging:
    window._follow(markup.PLUGS)
    assert window._plugging
    assert window._plugging.isVisible()
    return window._plugging


def paste(dialog: Plugging, text: str) -> None:
    dialog._pasted.setPlainText(text)


def is_connected(dialog: Plugging) -> bool:
    return dialog._details._state.text() == "● つながっています"


def field(dialog: Plugging, name: str) -> QLineEdit:
    return next(f for f in dialog.findChildren(QLineEdit) if f.accessibleName() == name and f.isVisible())


def test_the_first_one(desk: Desk, window: Window, home: Path) -> None:
    dialog = opened(window)
    # There is nothing to go back to.
    assert dialog._pages.currentIndex() == 1 and dialog._back.isHidden()
    assert not dialog._take.isEnabled()
    paste(dialog, json.dumps({"mcpServers": {"notes": {"command": HERE[0], "args": HERE[1:]}}}))
    # What is going to run is seen before it does.
    assert "a_plug.py" in seen(dialog._found).replace("\u200b", "")
    assert "あなたと同じことができます" in seen(dialog._found)
    field(dialog, "名前").setText("メモ帳")
    dialog._take.click()
    assert dialog._pages.currentIndex() == 0
    desk.wait(lambda: is_connected(dialog))
    details = dialog._details
    titles = [details._tools.topLevelItem(at).text(0) for at in range(details._tools.topLevelItemCount())]  # type: ignore[union-attr]
    assert titles[:2] == ["メモを探す（見るだけ）", "メモを足す"]
    assert {choice.currentData() for choice in details._choices.values()} == {Leave.ASK}
    # The user lets it look without asking,
    details._readers.click()
    assert details._choices["search"].currentData() == Leave.GIVEN and details._readers.isHidden()
    # ...and wants it to leave something alone.
    never = details._choices["breaks"]
    never.setCurrentIndex(never.findData(Leave.REFUSED))
    never.activated.emit(never.currentIndex())
    allow = json.loads((home / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]["メモ帳"]["allow"]
    assert allow == {"search": "auto", "breaks": "never"}
    # This takes no new start.
    desk.rest()
    assert is_connected(dialog)
    dialog.reject()
    write(window, "/mcp")
    desk.wait(lambda: "確認しない search" in last(window)[1])
    assert "しない breaks" in last(window)[1]


def test_what_makes_no_sense_is_said_while_it_is_there(window: Window) -> None:
    dialog = opened(window)
    paste(dialog, '{"mcpServers": {"a": {}}}')
    assert dialog._hint.isVisible() and not dialog._take.isEnabled()
    paste(dialog, "https://a.example/mcp")
    assert dialog._hint.isHidden() and dialog._take.isEnabled()
    assert "JARVIS が渡した言葉が送られます" in seen(dialog._found)
    paste(dialog, '{"a": {"url": "https://a.example/mcp"}, "b": {"command": "b"}}')
    for name in dialog.findChildren(QLineEdit):
        if name.accessibleName() == "名前":
            name.setText("c")
    dialog._take.click()
    assert dialog._said.text() == "同じ名前が二つあります。" and not book.read()
    paste(dialog, "")
    assert dialog._hint.isHidden() and not dialog._take.isEnabled()


def test_the_key_can_come_later(desk: Desk, window: Window, home: Path, kept: dict[str, str]) -> None:
    with at_an_address(key="s3cret") as url:
        dialog = opened(window)
        paste(dialog, json.dumps({"notes": {"url": url, "headers": {"X-Notes-Key": "${NOTES_KEY}"}}}))
        dialog._take.click()
        desk.wait(lambda: "まだありません" in dialog._details._state.text())
        key = field(dialog, "NOTES_KEY")
        assert key.placeholderText().startswith("ここに") and key.echoMode() is QLineEdit.EchoMode.Password
        QTest.keyClicks(key, "wrong")
        QTest.keyClick(key, Qt.Key.Key_Return)
        desk.wait(lambda: "受け付けられません" in dialog._details._state.text())
        key = field(dialog, "NOTES_KEY")
        assert not key.text() and key.placeholderText().startswith("入力済み")
        QTest.keyClicks(key, "s3cret")
        button(dialog._details._keys, "保存").click()
        desk.wait(lambda: is_connected(dialog))
        assert kept["mcp notes NOTES_KEY"] == "s3cret"
        assert "s3cret" not in (home / "mcp.json").read_text(encoding="utf-8")
        dialog.reject()


def test_signing_in(desk: Desk, window: Window, monkeypatch: pytest.MonkeyPatch) -> None:
    door, visited = Doorkeeper(), []

    def browser(address: QUrl) -> bool:
        visited.append(address.host())
        build_opener(ProxyHandler({})).open(address.toString(), timeout=5).close()
        return True

    monkeypatch.setattr(QDesktopServices, "openUrl", browser)
    with at_an_address(door=door) as url:
        dialog = opened(window)
        paste(dialog, url)
        field(dialog, "名前").setText("notes")
        dialog._take.click()
        sign_in = dialog._details._sign_in
        desk.wait(sign_in.isVisible)
        door.refuses = True
        sign_in.click()
        assert sign_in.text() == "サインインをやめる"
        desk.wait(lambda: "サインインしませんでした" in dialog._said.text())
        assert sign_in.text() == "サインイン…"
        door.refuses = False
        sign_in.click()
        desk.wait(lambda: is_connected(dialog))
        assert sign_in.isHidden() and not dialog._said.text() and visited == ["127.0.0.1"] * 2
        dialog.reject()


def test_one_that_is_off(desk: Desk, window: Window) -> None:
    for name in "ab":
        book.write(book.Plug(name, command=HERE[0], args=tuple(HERE[1:])))
    dialog = opened(window)
    window._to_app(lambda app: app.plug_in())
    assert dialog._pages.currentIndex() == 0
    desk.wait(lambda: is_connected(dialog))
    first = dialog._list.topLevelItem(0)
    assert first
    first.setCheckState(0, Qt.CheckState.Unchecked)
    desk.wait(lambda: not book.read()["a"].on)
    desk.wait(lambda: "使わない設定です" in dialog._details._state.text())
    assert dialog._details._tools.isHidden()
    desk.wait(lambda: window._app and list(window._app.plugged) == ["b"])
    second = dialog._list.topLevelItem(1)
    assert second
    dialog._list.setCurrentItem(second)
    assert dialog._details.plug.name == "b"
    desk.wait(lambda: is_connected(dialog))
    # What it is called may be said in other words, and that is kept as soon as the user is somewhere else.
    dialog._details._words.setText("手帳、 ノート,")
    QApplication.sendEvent(dialog._details._words, QEvent(QEvent.Type.FocusOut))
    dialog._details._words.editingFinished.emit()
    assert book.read()["b"].words == ("手帳", "ノート")
    dialog.reject()


def test_one_goes(desk: Desk, window: Window, kept: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    kept["mcp notes KEY"] = "s3cret"
    book.write(book.Plug("notes", "http://127.0.0.1:9/mcp", {"X-Key": "${KEY}"}))
    dialog = opened(window)
    asked = answer(monkeypatch, "やめる")
    button(dialog._details, "消す…").click()
    assert asked == ["「notes」を消しますか。キーやサインインの記録も、一緒に消えます。"] and kept
    answer(monkeypatch, "消す")
    button(dialog._details, "消す…").click()
    assert not book.read() and not kept
    assert dialog._pages.currentIndex() == 1
    dialog.reject()


def test_a_file_that_makes_no_sense(desk: Desk, window: Window, home: Path) -> None:
    (home / "mcp.json").write_text("nothing", encoding="utf-8")
    dialog = opened(window)
    assert "mcp.json" in dialog._said.text() and dialog._pages.currentIndex() == 0
    dialog.reject()


def test_without_jarvis(desk: Desk, screen: QApplication, home: Path, window: Window) -> None:
    book.write(book.Plug("notes", "http://127.0.0.1:9/mcp"))
    dialog = Plugging(window._worker, lambda: None)
    dialog.show()
    assert dialog._details._state.text() == "● JARVIS が動いていません"
    assert dialog._details._again.isHidden() and dialog.findChildren(QLabel)
    dialog.reject()
    assert config.load()
