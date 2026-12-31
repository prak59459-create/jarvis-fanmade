"""The pages 「家電」 and 「記録」 of the window, and how the home is connected there."""

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from a_home import HomeAssistant, come_back
from a_window import Open, bubbles, is_ready, write
from conftest import Desk, StubServer
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QDesktopServices, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QLabel,
    QMessageBox,
    QPushButton,
    QTreeWidgetItem,
    QWidget,
)

from jarvis import config, keys
from jarvis.home import machine, sign_in
from jarvis.home.machine import NotBuilt
from jarvis.tell import Teller
from jarvis.window import home as home_page
from jarvis.window.connect import Connecting
from jarvis.window.home import Slider, Steps, Tile
from jarvis.window.main import Window

CHAT, HOME, RECORD = range(3)


@pytest.fixture
def ha() -> Iterator[HomeAssistant]:
    with HomeAssistant().beside() as ha:
        yield ha


@pytest.fixture
def kept(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    kept: dict[str, str] = {}
    monkeypatch.delenv(sign_in.KEY.key_variable, raising=False)
    monkeypatch.setattr(keys, "save", lambda lock, key: kept.update({lock.id: key}))
    monkeypatch.setattr(keys, "find", lambda lock: kept.get(lock.id))
    monkeypatch.setattr(keys, "forget", lambda lock: bool(kept.pop(lock.id, None)))
    monkeypatch.setattr(sign_in, "_USUAL", ())
    return kept


@pytest.fixture
def window(
    desk: Desk, ollama: StubServer, open_window: Open, ha: HomeAssistant, kept: dict[str, str]
) -> Window:
    """JARVIS with a home, on the page that shows it."""
    kept[sign_in.KEY.id] = HomeAssistant.KEY
    config.change({"home.url": ha.url, "home.room": "リビング"})
    window: Window = open_window()
    desk.wait(is_ready(window))
    desk.wait(lambda: window._home._tiles)
    show(window, HOME)
    return window


def show(window: Window, view: int) -> None:
    window._tabs.button(view).click()


def tile(window: Window, id: str) -> Tile:
    return window._home._tiles[id]


def seen(part: QWidget) -> str:
    return " ".join(label.text() for label in part.findChildren(QLabel) if label.isVisibleTo(part))


def button(part: QWidget, text: str) -> QPushButton:
    return next(b for b in part.findChildren(QPushButton) if b.text() == text)


def answer(monkeypatch: pytest.MonkeyPatch, button: str) -> list[str]:
    """What the user will click whenever they are asked. Returns the questions."""
    asked: list[str] = []

    def exec(box: QMessageBox) -> int:
        asked.append(box.text())
        (clicked,) = [b for b in box.buttons() if b.text() == button]
        monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: clicked)
        return 0

    monkeypatch.setattr(QMessageBox, "exec", exec)
    return asked


# The home


def test_without_a_home_the_page_says_how_to_get_one(
    desk: Desk, ollama: StubServer, open_window: Open, kept: dict[str, str]
) -> None:
    window = open_window()
    desk.wait(is_ready(window))
    show(window, HOME)
    assert "まだつながっていません" in seen(window._home)
    button(window._home, "家電をつなぐ…").click()
    assert window._connecting
    assert window._connecting.isVisible()
    window._connecting.reject()


def test_every_room_is_there(window: Window) -> None:
    rooms = [seen(room) for room in window._home._rooms]
    assert rooms[0].startswith("リビング 21.4°  38% ")
    assert [text.split()[0] for text in rooms] == ["リビング", "寝室", "キッチン", "玄関", "そのほか"]
    assert "エアコン 暖房 22°" in rooms[0]
    assert "ガレージ 閉" in rooms[4]
    assert button(window._home, "映画モード").isVisible()


def test_a_click_switches_the_lamp(desk: Desk, window: Window, ha: HomeAssistant) -> None:
    bed = tile(window, "light.bed")
    assert "オフ" in seen(bed)
    button(bed, "つける").click()
    desk.wait(lambda: ha.states["light.bed"]["state"] == "on")
    desk.wait(lambda: bed._tap.text() == "消す")
    assert bed.property("on")
    # It is seen that it is done, so nothing is said about it.
    assert all(kind == "note" for kind, _ in bubbles(window)[1:])


def test_a_slider(desk: Desk, window: Window, ha: HomeAssistant) -> None:
    ceiling = tile(window, "light.ceiling")
    slider = ceiling._level
    assert isinstance(slider, Slider)
    assert slider._bar.value() == 60
    assert slider._bar.accessibleName() == "シーリングライトの明るさ"
    # The wheel scrolls the page, and leaves the light alone.
    here = QPointF(5, 5)
    QApplication.sendEvent(
        slider._bar,
        QWheelEvent(
            here,
            slider._bar.mapToGlobal(here),
            QPoint(),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        ),
    )
    assert slider._bar.value() == 60
    # On the way to the right value nothing is sent.
    for _ in range(3):
        QTest.keyClick(slider._bar, Qt.Key.Key_PageDown)
    desk.wait(lambda: ha.calls)
    assert ha.calls == [("light.turn_on", ("light.ceiling",), {"brightness_pct": 30})]
    desk.wait(lambda: "30%" in seen(ceiling))
    # All the way down is off.
    QTest.keyClick(slider._bar, Qt.Key.Key_Home)
    QTest.keyClick(slider._bar, Qt.Key.Key_PageDown)


def test_down_to_nothing_is_off(desk: Desk, window: Window, ha: HomeAssistant) -> None:
    window._home.touched.emit("light.ceiling", "set_brightness", 0.0, False)
    desk.wait(lambda: ha.calls)
    assert ha.calls == [("light.turn_off", ("light.ceiling",), {})]


def test_warmer(desk: Desk, window: Window, ha: HomeAssistant) -> None:
    living = tile(window, "climate.living")
    steps = living._level
    assert isinstance(steps, Steps)
    for _ in range(3):
        steps._more.click()
    assert steps._value.text() == "23.5°"
    desk.wait(lambda: ha.calls)
    assert ha.calls == [("climate.set_temperature", ("climate.living",), {"temperature": 23.5})]


def test_another_mode(desk: Desk, window: Window, ha: HomeAssistant) -> None:
    modes = tile(window, "climate.living")._modes
    assert isinstance(modes, QComboBox)
    assert modes.currentText() == "暖房"
    modes.activated.emit(modes.findText("除湿"))
    desk.wait(lambda: ha.states["climate.living"]["state"] == "dry")


def test_the_door_takes_a_second_click(
    desk: Desk, window: Window, ha: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = tile(window, "lock.entrance")
    asked = answer(monkeypatch, "やめる")
    button(lock, "解錠").click()
    desk.rest(0.1)
    assert asked == ["スマートロックを開けますか？"]
    assert ha.calls == []
    answer(monkeypatch, "開ける")
    button(lock, "解錠").click()
    desk.wait(lambda: ha.states["lock.entrance"]["state"] == "unlocked")
    desk.wait(lambda: lock._tap.text() == "施錠")


def test_a_scene(desk: Desk, window: Window, ha: HomeAssistant) -> None:
    button(window._home, "映画モード").click()
    desk.wait(lambda: ("scene.turn_on", ("scene.movie",), {}) in ha.calls)


def test_what_is_said_is_seen_there_too(desk: Desk, window: Window) -> None:
    write(window, "寝室の電気をつけて")
    desk.wait(lambda: window._latest.isVisible())
    assert window._latest.text() == "寝室の電気をつけました。"
    show(window, CHAT)
    assert not window._latest.isVisible()
    assert ("jarvis", "寝室の電気をつけました。") in [
        (kind, text.split("\n")[-1]) for kind, text in bubbles(window)
    ]


def test_home_assistant_goes_away_and_comes_back(desk: Desk, window: Window, ha: HomeAssistant) -> None:
    assert window._app
    told = window._app._door._board.everything()["home"]
    window._home.show_home({**told, "status": "unreachable"})
    assert "つながりません" in seen(window._home)
    assert not window._home._list.isVisible()
    window._home.show_home({**told, "status": "refused"})
    assert button(window._home, "家電をつなぐ…").isVisible()
    window._home.show_home(told)
    assert window._home._list.isVisible()
    window._home.show_home({**told, "rooms": [], "scenes": []})
    assert "まだ選ばれていません" in seen(window._home)
    button(window._home, "使う家電を選ぶ…").click()
    assert window._connecting
    desk.wait(lambda: window._connecting and window._connecting._things.topLevelItemCount())
    window._connecting.reject()


# What was done


def test_the_record(desk: Desk, window: Window, ha: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> None:
    ha.stuck.add("cover.living")
    write(window, "寝室の電気をつけて")
    desk.wait(lambda: ha.states["light.bed"]["state"] == "on")
    window._home.touched.emit("lock.entrance", "unlock", None, True)
    desk.wait(lambda: ha.states["lock.entrance"]["state"] == "unlocked")
    desk.rest(0.1)
    show(window, RECORD)
    page = window._record
    desk.wait(lambda: "玄関のスマートロックを開ける" in seen(page))
    assert "画面で操作、確認済み" in seen(page)
    assert "「寝室の電気をつけて」" in seen(page)
    (undo,) = [
        b for b in page.findChildren(QPushButton) if b.accessibleName() == "寝室の電気をつけるを元に戻す"
    ]
    undo.click()
    desk.wait(lambda: ha.states["light.bed"]["state"] == "off")
    desk.wait(lambda: "元に戻す（寝室の電気をつける）" in seen(page))
    asked = answer(monkeypatch, "消す")
    button(page, "記録を消す…").click()
    desk.wait(lambda: "まだ何もしていません" in seen(page))
    assert "全部消しますか" in asked[0]


def test_what_is_forbidden_stays_undone(
    desk: Desk, window: Window, ha: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = window._app
    window.open_settings("許可")
    dialog = window._dialog
    assert dialog
    dialog._fields["allow.home"][1]("never")
    dialog.accept()
    button(tile(window, "light.bed"), "つける").click()
    desk.wait(lambda: any("しない設定" in text for _, text in bubbles(window)))
    assert ha.calls == []
    # JARVIS did not have to start again for that.
    assert window._app is before
    assert config.load().allow.home == "never"


# How it is connected


def connecting(desk: Desk, window: Window) -> Connecting:
    window.open_home()
    dialog = window._connecting
    assert dialog
    return dialog


def listed(dialog: Connecting) -> dict[str, QTreeWidgetItem]:
    found = {}
    for number in range(dialog._things.topLevelItemCount()):
        room = dialog._things.topLevelItem(number)
        assert room
        for place in range(room.childCount()):
            thing = room.child(place)
            assert thing
            found[f"{room.text(0)}/{thing.text(0)}"] = thing
    return found


def test_the_user_signs_in(
    desk: Desk,
    ollama: StubServer,
    open_window: Open,
    ha: HomeAssistant,
    kept: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = open_window()
    desk.wait(is_ready(window))
    dialog = connecting(desk, window)
    desk.wait(lambda: "見つかりませんでした" in dialog._found.text())
    dialog._begin.click()
    assert dialog._said.text() == "アドレスを入力してください。"
    dialog._where.setEditText("http://home.example.com")
    dialog._begin.click()
    assert "盗み見られる" in dialog._said.text()

    dialog._where.setEditText(ha.url)
    opened: list[str] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    dialog._begin.click()
    assert not dialog._begin.isEnabled()
    desk.wait(lambda: opened)
    # The user thinks better of it, and then tries again.
    dialog._stop_waiting.click()
    desk.wait(dialog._begin.isEnabled)
    assert dialog._said.text() == "やめました。"
    dialog._begin.click()
    desk.wait(lambda: len(opened) == 2)
    assert "JARVIS とつながりました" in come_back(opened[1]).text
    desk.wait(lambda: listed(dialog))
    assert kept == {"home assistant": HomeAssistant.KEY}
    assert "「うち」とつながっています。28 個のうち 28 個を使えます。" in dialog._state.text()
    # JARVIS has them already.
    desk.wait(lambda: "light.bed" in window._home._tiles)
    dialog.reject()


def test_what_jarvis_may_use(desk: Desk, window: Window, ha: HomeAssistant) -> None:
    dialog = connecting(desk, window)
    desk.wait(lambda: listed(dialog))
    things = listed(dialog)
    assert dialog._room.currentText() == "リビング"
    # A lock is a lock, whatever it is called.
    assert "玄関/スマートロック（鍵）" in things
    things["玄関/スマートロック（鍵）"].setCheckState(0, Qt.CheckState.Unchecked)
    desk.wait(lambda: "lock.entrance" not in ha.open)
    desk.wait(lambda: "lock.entrance" not in window._home._tiles)
    # A whole room at once
    room = dialog._things.topLevelItem(1)
    assert room
    assert room.text(0) == "寝室"
    room.setCheckState(0, Qt.CheckState.Unchecked)
    desk.wait(lambda: not {"light.bed", "climate.bed", "cover.bed"} & ha.open)
    dialog._room.setCurrentIndex(dialog._room.findText("キッチン"))
    dialog._room.activated.emit(dialog._room.currentIndex())
    assert config.load().home.room == "キッチン"
    dialog.reject()


def test_the_home_is_let_go(desk: Desk, window: Window, kept: dict[str, str]) -> None:
    dialog = connecting(desk, window)
    desk.wait(lambda: listed(dialog))
    button(dialog, "つながないようにする").click()
    assert kept == {}
    assert config.load().home.url == ""
    desk.wait(lambda: "まだつながっていません" in seen(window._home))
    dialog.reject()


@pytest.mark.parametrize("works", [True, False])
def test_a_home_assistant_is_made_here(
    desk: Desk,
    ollama: StubServer,
    open_window: Open,
    kept: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    works: bool,
) -> None:
    async def build(folder: Path, tell: Teller) -> str:
        tell.step(1, 4, "VirtualBox")
        await asyncio.sleep(0.05)
        if not works:
            raise NotBuilt("VirtualBox を入れられませんでした。")
        return "http://homeassistant.local:8123"

    async def start() -> None:
        started.append(True)

    opened: list[str] = []
    started: list[bool] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    monkeypatch.setattr(machine, "trouble", lambda folder: "")
    monkeypatch.setattr(machine, "build", build)
    monkeypatch.setattr(machine, "start", start)
    window = open_window()
    desk.wait(is_ready(window))
    dialog = connecting(desk, window)
    button(dialog, "このパソコンに作る…").click()
    assert dialog._pages.currentIndex() == 1
    desk.wait(lambda: dialog._stop.text() == "戻る")
    assert config.load().home.machine is works
    if works:
        assert opened == ["http://homeassistant.local:8123"]
        desk.wait(lambda: started)
    dialog._stop.click()
    assert dialog._pages.currentIndex() == 0
    assert dialog._where.currentText() == ("http://homeassistant.local:8123" if works else "")
    dialog.reject()


def test_what_speaks_against_a_machine(
    desk: Desk,
    ollama: StubServer,
    open_window: Open,
    kept: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(machine, "trouble", lambda folder: "メモリが足りません。")
    window = open_window()
    dialog = connecting(desk, window)
    button(dialog, "このパソコンに作る…").click()
    assert (dialog._said.text(), dialog._pages.currentIndex()) == ("メモリが足りません。", 0)
    dialog.reject()


def test_a_wrong_key_leads_back_to_the_dialog(
    desk: Desk, ollama: StubServer, open_window: Open, ha: HomeAssistant, kept: dict[str, str]
) -> None:
    kept[sign_in.KEY.id] = "an old key"
    config.change({"home.url": ha.url})
    window = open_window()
    desk.wait(lambda: any("「家電をつなぐ」で、もう一度" in text for _, text in bubbles(window)))
    window._follow("jarvis:home")
    dialog = window._connecting
    assert dialog
    desk.wait(lambda: "もう一度つないで" in dialog._state.text())
    dialog.reject()


def test_hands_off(desk: Desk, window: Window, monkeypatch: pytest.MonkeyPatch) -> None:
    """What comes in while somebody is at a slider does not pull it out of their hand."""
    ceiling = tile(window, "light.ceiling")
    slider = ceiling._level
    assert isinstance(slider, Slider)
    thing: dict[str, Any] = dict(ceiling._thing)
    QTest.keyClick(slider._bar, Qt.Key.Key_PageDown)
    ceiling.show_thing(thing)
    assert slider._bar.value() == 50
    monkeypatch.setattr(home_page, "_HANDS_OFF", 0.0)
    desk.wait(lambda: not slider._settled.isActive())
    slider.show_level({**thing["level"], "value": 20})
    assert slider._bar.value() == 20
