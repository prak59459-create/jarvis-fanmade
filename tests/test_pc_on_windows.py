"""What Windows itself does for JARVIS. Nothing is played here: these tests take a real one."""

import asyncio
import sys
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from a_computer import do

from jarvis.core.hands import CannotDo
from jarvis.pc import bin, eventlog, media, page, sound, state, windows
from jarvis.pc.apps import Apps, kill, programs
from jarvis.pc.desk import Desk
from jarvis.pc.folders import KNOWN
from jarvis.pc.sound import Level
from jarvis.pc.windows import Window

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="takes Windows")


def soon[T](what: Callable[[], T | None], seconds: float = 20) -> T:
    """What comes of it, as soon as something does."""
    ends = time.monotonic() + seconds
    while not (found := what()):
        assert time.monotonic() < ends, "it does not happen"
        time.sleep(0.2)
    return found


def window_of(program: str) -> Window | None:
    return next((window for window in windows.windows() if window.program.lower() == program), None)


@pytest.fixture
def notepad() -> Iterator[Window]:
    windows.start("notepad.exe")
    yield soon(lambda: window_of("notepad"))
    kill(programs("notepad"))


def test_powershell() -> None:
    found = windows.rows("1..2 | ForEach-Object { [pscustomobject]@{ number = $_; name = '日本語「」' } }")
    assert found == [{"number": 1, "name": "日本語「」"}, {"number": 2, "name": "日本語「」"}]
    assert windows.rows("@()") == []
    with pytest.raises(CannotDo, match="だめ"):
        windows.powershell("throw 'だめ'")
    with pytest.raises(CannotDo, match="返事がありません"):
        windows.powershell("Start-Sleep 20", 2)


def test_a_window(notepad: Window) -> None:
    assert notepad.maker and notepad.title
    assert windows.is_there(notepad)
    windows.minimise(notepad)
    assert windows.show(notepad) and windows.in_front() == notepad.handle
    # Notepad writes down what time it is when this key is pressed.
    windows.press("f5")
    soon(lambda: (now := window_of("notepad")) and now.title.startswith("*"))
    windows.close(notepad)
    time.sleep(1)
    # It asks whether to save that.
    assert windows.is_there(notepad)


async def test_an_app_by_its_name() -> None:
    apps = Apps()
    apps.look()
    assert len(apps.all) > 10
    app = apps.find("メモ帳")
    assert app
    desk = Desk(apps)
    try:
        await do(desk.grasp("メモ帳を開いて"))
        soon(lambda: window_of("notepad"))
        assert (await do(desk.grasp("メモ帳を閉じて"))).said == f"{app.name}を閉じました。"
        assert window_of("notepad") is None
    finally:
        kill(programs("notepad"))


def test_what_was_thrown_away_comes_back(tmp_path: Path) -> None:
    file, folder = tmp_path / "メモ.txt", tmp_path / "旅行 2026"
    file.write_text("大事", encoding="utf-8")
    folder.mkdir()
    (folder / "切符.txt").write_text("8番", encoding="utf-8")
    before, _ = windows.in_the_bin()
    windows.recycle([file, folder])
    assert not file.exists() and not folder.exists()
    assert windows.in_the_bin()[0] >= before + 2
    for thing in (file, folder):
        bin.put_back(thing)
    assert file.read_text(encoding="utf-8") == "大事"
    assert (folder / "切符.txt").read_text(encoding="utf-8") == "8番"
    with pytest.raises(CannotDo, match="ごみ箱にもうありません"):
        bin.put_back(tmp_path / "ほか.txt")


def test_the_folders_of_the_user() -> None:
    for name in KNOWN:
        folder = windows.folder(name)
        assert folder is None or folder.is_absolute()
    assert (desktop := windows.folder("desktop")) and desktop.is_dir()


def test_the_colours() -> None:
    before = windows.is_dark()
    try:
        windows.make_dark(not before)
        assert windows.is_dark() is not before
    finally:
        windows.make_dark(before)


def test_what_windows_has_written_down() -> None:
    for trouble in eventlog.troubles(24 * 30):
        assert trouble.source and trouble.count > 0 and trouble.last.year > 2000


def test_the_network() -> None:
    now = state.network()
    assert now.connections and now.names and now.internet
    assert all(one.adapter for one in now.connections)
    assert state.address().count(".") == 3


def test_the_sound() -> None:
    try:
        before = sound.level()
    except CannotDo as why:
        assert str(why) == sound.NO_SPEAKER
        pytest.skip("this computer has no loudspeaker")
    try:
        sound.set_level(Level(23, True))
        assert sound.level() == Level(23, True)
        assert all(0 <= one.percent <= 100 for one in sound.of_apps().values())
    finally:
        sound.set_level(before)


def test_what_plays() -> None:
    # In a thread of its own, as in JARVIS: the first one belongs to the windows.
    with ThreadPoolExecutor() as another:
        playing = another.submit(lambda: asyncio.run(media.now())).result()
    assert [one for one in playing if not one.paused] == []


def test_the_page_in_the_browser(tmp_path: Path) -> None:
    file = tmp_path / "page.html"
    file.write_text(
        "<html><head><meta charset='utf-8'><title>お店</title></head><body><h1>本日の営業</h1>"
        "<p>10時から19時まで開いています。</p></body></html>",
        encoding="utf-8",
    )
    edge = next(
        (
            path
            for root in ("C:/Program Files (x86)", "C:/Program Files")
            if (path := Path(root, "Microsoft/Edge/Application/msedge.exe")).exists()
        ),
        None,
    )
    if edge is None:
        pytest.skip("this computer has no Edge")
    import subprocess

    where = f"--user-data-dir={tmp_path / 'edge'}"
    browser = subprocess.Popen([edge, where, "--no-first-run", "--new-window", file.as_uri()])
    try:
        window = soon(lambda: window_of("msedge"), 60)
        said = page.read(window)
        assert "題名: お店" in said and "10時から19時まで開いています。" in said and "page.html" in said
    finally:
        kill(programs("msedge"))
        browser.wait(10)
