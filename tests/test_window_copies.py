"""The dialog 「控えと引っ越し」: copies are made in it, and JARVIS goes back to one of them."""

import json
import platform
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from a_window import Open, answer, bubbles, button, is_ready, last, seen, write
from conftest import Desk, StubServer
from PySide6.QtWidgets import QCheckBox, QFileDialog, QMessageBox, QPushButton

from jarvis import config
from jarvis.backup import copies
from jarvis.window import markup, start
from jarvis.window.copies import Back, Copying
from jarvis.window.main import Window


@pytest.fixture
def window(desk: Desk, ollama: StubServer, open_window: Open, kept: dict[str, str]) -> Window:
    window: Window = open_window()
    desk.wait(is_ready(window))
    return window


def opened(desk: Desk, window: Window) -> Copying:
    window._follow(markup.COPIES)
    dialog = window._copying
    assert dialog and dialog.isVisible()
    desk.rest()
    return dialog


def lines(dialog: Copying) -> list[str]:
    """How much is kept in each of them."""
    there = dialog._list
    return [there.topLevelItem(at).text(1) for at in range(there.topLevelItemCount())]  # type: ignore[union-attr]


def tell(desk: Desk, window: Window, text: str, reply: str) -> None:
    write(window, text)
    desk.wait(lambda: last(window) == ("jarvis", reply))


def chosen(dialog: Copying) -> Back:
    """What is asked before JARVIS goes back."""
    (question,) = dialog.findChildren(Back)
    assert question.isVisible()
    return question


def test_back_to_what_it_was(desk: Desk, window: Window, home: Path) -> None:
    tell(desk, window, "猫の名前はモモって覚えて", "猫の名前はモモ、と覚えました。")
    dialog = opened(desk, window)
    assert lines(dialog) == [] and not dialog._back.isEnabled() and not dialog._drop.isEnabled()
    dialog._make.click()
    assert not dialog._make.isEnabled()
    desk.wait(lambda: lines(dialog) == ["1 件"])
    assert "作りました。" in seen(dialog) and dialog._make.isEnabled()
    dialog.reject()
    tell(desk, window, "車のナンバーは1234って覚えて", "車のナンバーは1234、と覚えました。")

    dialog = opened(desk, window)
    desk.wait(lambda: lines(dialog) == ["1 件"])
    dialog._back.click()
    question = chosen(dialog)
    assert question.memory.isChecked() and not question.setup.isChecked()
    assert "JARVIS は起動し直します" in seen(question) and "自分で書き出した" not in seen(question)
    # Something has to come back.
    question.memory.click()
    assert not question._yes.isEnabled()
    question.memory.click()
    before = window._app
    question._yes.click()
    desk.wait(lambda: window._app is not before and is_ready(window)())
    assert any("の控えに戻しました。" in text for _, text in bubbles(window))
    tell(desk, window, "覚えてることを教えて", "覚えているのは、1件です。猫の名前はモモ。")
    # And what was there before can be had again.
    assert [copy.notes for copy in copies.there_are()] == [2, 1]


def test_to_another_computer_and_what_is_wrong(
    desk: Desk,
    window: Window,
    home: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    tell(desk, window, "猫の名前はモモって覚えて", "猫の名前はモモ、と覚えました。")
    (home / "mcp.json").write_text(json.dumps({"mcpServers": {"web": {"url": "https://example.com/mcp"}}}))
    dialog = opened(desk, window)
    asked: list[str] = []

    def save(parent: object, title: str, name: str, kind: str) -> tuple[str, str]:
        asked.append(name)
        return str(elsewhere / "mine.zip"), kind

    monkeypatch.setattr(QFileDialog, "getSaveFileName", save)
    button(dialog, "ファイルに書き出す…").click()
    desk.wait(lambda: "に書き出しました。" in seen(dialog))
    assert asked[0].endswith(f"JARVIS {datetime.now():%Y-%m-%d}.zip")
    desk.wait(dialog._in.isEnabled)

    (elsewhere / "photos.zip").write_bytes(b"...")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(elsewhere / "photos.zip"), ""))
    button(dialog, "ファイルから読み込む…").click()
    assert "JARVIS の控えではないか" in seen(dialog)
    monkeypatch.setattr(platform, "node", lambda: "NEW-PC")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(elsewhere / "mine.zip"), ""))
    button(dialog, "ファイルから読み込む…").click()
    question = chosen(dialog)
    assert question.memory.isChecked() and question.setup.isChecked()
    assert "自分で書き出したファイルだけ" in seen(question) and "API キー" in seen(question)
    before = window._app
    question._yes.click()
    desk.wait(lambda: window._app is not before and is_ready(window)())
    assert json.loads((home / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]["web"]["disabled"]


def test_if_it_can_not_go_back_jarvis_goes_on(
    desk: Desk, window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    tell(desk, window, "猫の名前はモモって覚えて", "猫の名前はモモ、と覚えました。")
    dialog = opened(desk, window)
    dialog._make.click()
    desk.wait(lambda: lines(dialog) == ["1 件"])
    dialog._back.click()
    (made,) = copies.there_are()
    made.file.write_bytes(made.file.read_bytes()[:-300])
    before = window._app
    chosen(dialog)._yes.click()
    desk.wait(lambda: window._app is not before and is_ready(window)())
    assert any("控えに戻せません" in text for kind, text in bubbles(window) if kind == "problem")
    tell(desk, window, "覚えてることを教えて", "覚えているのは、1件です。猫の名前はモモ。")


def test_what_is_set(
    desk: Desk,
    window: Window,
    tmp_path_factory: pytest.TempPathFactory,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    dialog = opened(desk, window)
    assert dialog._daily.isChecked()
    dialog._daily.click()
    assert not config.load().backup.daily and window._config.backup.daily is False
    app = window._app
    assert app
    desk.wait(lambda: not app._daily.config.daily)
    assert dialog._not_also.isHidden() and "置きません。" in seen(dialog)

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(home / "data" / "backup"))
    dialog._choose.click()
    desk.wait(lambda: "いつもの置き場所です" in seen(dialog))
    assert not config.load().backup.also
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(elsewhere))
    dialog._choose.click()
    desk.wait(lambda: config.load().backup.also == str(elsewhere))
    assert len(copies.there_are(elsewhere)) == 1 and str(elsewhere) in seen(dialog)
    desk.wait(lambda: len(lines(dialog)) == 1)

    asked = answer(monkeypatch, "消す")
    dialog._drop.click()
    desk.wait(lambda: lines(dialog) == [])
    assert "の控えを消しますか" in asked[0] and copies.there_are(elsewhere) == []
    dialog._not_also.click()
    assert not config.load().backup.also and dialog._not_also.isHidden()
    # Nothing of this needs a new start.
    assert window._app is app


def test_forgetting_reaches_the_copies(desk: Desk, window: Window, monkeypatch: pytest.MonkeyPatch) -> None:
    tell(desk, window, "猫の名前はモモって覚えて", "猫の名前はモモ、と覚えました。")
    copies.make()
    write(window, "全部忘れて")
    desk.wait(lambda: last(window)[0] == "jarvis" and "毎日の控えからも消す" in last(window)[1])
    tell(desk, window, "はい", "全部忘れました。")
    desk.wait(lambda: [copy.notes for copy in copies.there_are()] == [0])


def test_settings_that_can_not_be_read(desk: Desk, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = home / "config.toml"
    file.write_text("[quick]\nthreads = 3\n", encoding="utf-8")
    copies.keep_settings()
    file.write_text("[quick]\nthreads = たくさん\n", encoding="utf-8")
    shown: list[list[str]] = []

    def exec(box: QMessageBox) -> int:
        shown.append([one.text() for one in box.buttons()])
        today = datetime.now()
        button(box, f"前の設定に戻す（{today.month}月{today.day}日）").click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", exec)
    loaded = start._load()
    assert loaded and loaded.quick.threads == 3 and len(shown) == 1


def test_there_may_be_no_former_settings(desk: Desk, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (home / "config.toml").write_text("[quick]\nthreads = 0\n", encoding="utf-8")

    def exec(box: QMessageBox) -> int:
        assert not any("前の設定" in one.text() for one in box.findChildren(QPushButton))
        button(box, "終了").click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", exec)
    assert start._load() is None


def test_a_damaged_memory_is_told_of(
    desk: Desk, ollama: StubServer, open_window: Open, kept: dict[str, str], home: Path
) -> None:
    file = home / "data" / "jarvis.db"
    file.parent.mkdir()
    file.write_bytes(b"this is no database" * 100)
    window = open_window()
    desk.wait(is_ready(window))
    assert any("空から始めます" in text for kind, text in bubbles(window) if kind == "problem")
    tell(desk, window, "猫の名前はモモって覚えて", "猫の名前はモモ、と覚えました。")


def test_the_boxes_say_what_there_is(desk: Desk, home: Path) -> None:
    made = copies.make()
    question = Back(made)
    # Neither a memory nor settings
    assert [box.isEnabled() for box in question.findChildren(QCheckBox)] == [False, False]
    assert not question._yes.isEnabled()
    assert made.made > datetime.now() - timedelta(minutes=1)
    question.deleteLater()
