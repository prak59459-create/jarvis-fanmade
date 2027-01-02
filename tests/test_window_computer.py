"""The page 「パソコン」 of the window, and the folders that JARVIS may use."""

from pathlib import Path

import pytest
from a_window import Open, bubbles, button, is_ready, seen, write
from conftest import Desk, StubServer
from PySide6.QtWidgets import QCheckBox, QFileDialog, QProgressBar, QWidget

from jarvis import config
from jarvis.pc.machine import Machine, Snapshot
from jarvis.pc.state import GIB, Battery, Disk, Program
from jarvis.system import GpuLoad, Load
from jarvis.window.main import Window
from jarvis.window.options import Settings

COMPUTER = 2
NOW = Snapshot(
    Load(12.4, 14 * 1024, 32 * 1024, GpuLoad("GeForce RTX 3060", 38, 8600, 12288, 52)),
    [Disk("C:", 1000 * GIB, 400 * GIB), Disk("D:", 2000 * GIB, 1500 * GIB)],
    None,
    [Program("Google Chrome", 4.2, 3 * GIB, 31), Program("Ollama", 1.2, GIB, 2)],
    19_230,
    [],
)


@pytest.fixture
def now(monkeypatch: pytest.MonkeyPatch) -> list[Snapshot]:
    """How the computer is at each look; the last one stays."""
    now = [NOW]
    monkeypatch.setattr(Machine, "snapshot", lambda self: now.pop(0) if len(now) > 1 else now[0])
    monkeypatch.setattr(Machine, "network", lambda self: "有線でインターネットにつながっています。")
    monkeypatch.setattr("jarvis.window.computer._EVERY", 50)
    return now


@pytest.fixture
def window(desk: Desk, ollama: StubServer, open_window: Open, now: list[Snapshot]) -> Window:
    window: Window = open_window()
    desk.wait(is_ready(window))
    window._views.tabs.button(COMPUTER).click()
    desk.wait(window._views.computer._all.isVisible)
    return window


def test_how_the_computer_is_doing(desk: Desk, window: Window, now: list[Snapshot]) -> None:
    page = window._views.computer
    desk.wait(lambda: "Google Chrome" in seen(page))
    shown = seen(page)
    for text in ("12%", "起動から5時間20分", "44%", "14.0 / 32 GB", "38%", "52℃", "8.4 / 12 GB"):
        assert text in shown
    assert "C: 400 GB / 1.0 TB D: 1.5 TB / 2.0 TB" in shown and "Google Chrome 4% 3.0 GB" in shown
    assert "バッテリー" not in shown
    assert [bar.value() for bar in page._disks.findChildren(QProgressBar)] == [60, 25]

    # A laptop without a GPU, an app that is gone, and something that is not as it should be
    now.append(
        Snapshot(
            Load(97, 31 * 1024, 32 * 1024, None),
            NOW.disks[:1],
            Battery(12, False, 1500),
            NOW.programs[1:],
            60,
            ["バッテリーの残りが12%です。"],
        )
    )
    desk.wait(lambda: "バッテリーの残りが12%です。" in seen(page))
    shown = seen(page)
    assert "電源なしで動いています" in shown and "GPU" not in shown and "Google Chrome" not in shown


def test_nobody_measures_while_nobody_looks(desk: Desk, window: Window, now: list[Snapshot]) -> None:
    window._views.tabs.button(0).click()
    desk.rest(0.2)
    now[:] = [NOW, NOW, NOW]
    desk.rest(0.3)
    assert len(now) == 3
    window._views.tabs.button(COMPUTER).click()
    desk.wait(lambda: len(now) == 1)


def test_the_network_is_looked_at_when_it_is_asked_for(desk: Desk, window: Window) -> None:
    page = window._views.computer
    button(page, "ネットワークを調べる").click()
    assert "調べています…" in seen(page) and not page._ask.isEnabled()
    desk.wait(lambda: "有線でインターネットにつながっています。" in seen(page))
    assert button(page, "もう一度調べる").isEnabled()


def test_it_fits_into_a_small_window(desk: Desk, window: Window) -> None:
    window.resize(760, 560)
    desk.rest()
    page = window._views.computer
    assert {page._places.itemAtPosition(1, column).widget() for column in (0, 1)} == {  # type: ignore[union-attr]
        page._dials["GPU"],
        page._dials["GPU のメモリ"],
    }
    assert page._all.width() <= page._list.viewport().width()


def test_it_can_be_typed_too(desk: Desk, window: Window, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Machine, "report", lambda self: "CPU: 12%")
    monkeypatch.setattr(Machine, "busiest", lambda self: "- Google Chrome")
    write(window, "/pc")
    desk.wait(lambda: ("note", "CPU: 12%\n \n- Google Chrome") in bubbles(window))


def permissions(window: Window) -> tuple[Settings, QWidget]:
    """The settings, and the page in them that says what JARVIS may do."""
    window.open_settings("許可")
    dialog = window._dialog
    assert isinstance(dialog, Settings)
    return dialog, dialog._tabs.currentWidget()


def test_the_folders_that_jarvis_may_use(
    desk: Desk, window: Window, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = home / "仕事"
    work.mkdir()
    app = window._app
    assert app
    dialog, page = permissions(window)
    boxes = {box.text(): box for box in page.findChildren(QCheckBox)}
    assert boxes["ダウンロード"].isChecked()
    boxes["ピクチャ"].setChecked(False)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: work.as_posix())
    button(page, "ほかのフォルダを足す…").click()
    button(page, "ほかのフォルダを足す…").click()
    desk.rest()
    assert seen(page).count(str(work)) == 1
    dialog.accept()
    chosen = ("desktop", "documents", "downloads", "music", "videos", str(work))
    desk.wait(lambda: config.load().pc.folders == chosen)
    # JARVIS goes on, and knows of it.
    desk.wait(lambda: app._reach.folders == chosen)
    assert window._app is app

    dialog, page = permissions(window)
    button(page, "外す").click()
    dialog.accept()
    desk.wait(lambda: app._reach.folders == chosen[:-1])
