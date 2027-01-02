"""The window as a user meets it: the big files go to another folder, and then JARVIS is spoken to."""

import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QProgressBar, QWidget
from room import clap_twice, murmur, say

from jarvis import config, install, services
from jarvis.core import instant
from jarvis.voice import audio
from jarvis.window import look
from jarvis.window.main import Window

PICTURES = config.home() / "data" / "pictures"


@pytest.fixture(autouse=True)
def a_room() -> Iterator[None]:
    with murmur():
        yield


class User:
    """Sits in front of the screen, and watches while something is said or done."""

    def __init__(self, app: QApplication, window: Window) -> None:
        self._app, self._window = app, window

    def wait(self, what: str, wanted: Callable[[], object], seconds: float) -> None:
        ends = time.monotonic() + seconds
        while not wanted():
            if time.monotonic() > ends:
                self.look("trouble")
                raise AssertionError(f"{what} did not come. {self.state}: {self.seen}")
            self._app.processEvents()
            time.sleep(0.002)
        print(f"{time.strftime('%X')} {what}", flush=True)

    def rest(self, seconds: float) -> None:
        ends = time.monotonic() + seconds
        self.wait("a moment later", lambda: time.monotonic() > ends, seconds + 5)

    def does(self, act: Callable[..., None], *words: str) -> None:
        """Speaks or claps, while the window goes on."""
        voice = threading.Thread(target=act, args=words)
        voice.start()
        self.wait(f"{act.__name__} {' '.join(words)}", lambda: not voice.is_alive(), 30)

    def look(self, name: str) -> None:
        """Keeps a picture of the whole screen."""
        PICTURES.mkdir(parents=True, exist_ok=True)
        self.rest(0.5)
        screen = self._window.screen()
        picture = screen.grabWindow(0) if sys.platform == "win32" else self._window.grab()
        picture.save(str(PICTURES / f"{name}.png"))

    @property
    def state(self) -> str:
        return self._window._side._state.text()

    @property
    def seen(self) -> list[tuple[str, str]]:
        """What stands in the conversation: whose words, and which."""
        return [
            (
                str(bubble.property("kind")),
                " ".join(part.toPlainText() for part in bubble._parts if hasattr(part, "toPlainText")),
            )
            for bubble in self._window._chat._bubbles
        ]


@pytest.fixture
def user() -> Iterator[User]:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    app.setQuitOnLastWindowClosed(False)
    look.dress(app)
    window = Window(config.load())
    window.show()
    user = User(app, window)
    yield user
    window.close()
    user.wait("the end", lambda: window._gone, 30)


def text_of(widget: QWidget) -> str:
    return "\n".join(label.text() for label in widget.findChildren(QLabel))


def files(place: config.Folders) -> list[Path]:
    """The big files that are in these folders."""
    folders = (place.speech, place.voicevox, place.usual_models / "blobs")
    return [f for folder in folders if folder.exists() for f in folder.rglob("*") if f.is_file()]


def test_the_big_files_go_where_the_user_wants(user: User) -> None:
    places = [place for place in os.environ.get("JARVIS_MOVE_TO", "").split(os.pathsep) if place]
    if not places:
        pytest.skip("only where it is wanted: with folders in JARVIS_MOVE_TO, the first one on another drive")
    window, page = user._window, user._window._page
    before = window._config.folders
    there = len(files(before))
    assert there > 100
    program = services.ollama_program(window._config)
    window.begin(prepare=True)
    page.put_into(places[0])
    page._icon.setChecked(False)
    user.rest(1)
    user.look("the-setup")

    # The user breaks it off on the way.
    page._install.click()
    bars = page.report.findChildren
    user.wait("the first files", lambda: any(bar.value() > 10 for bar in bars(QProgressBar)), 60)
    page._stop.click()
    user.wait("the end of that", lambda: window._job is None, 60)
    user.look("broken-off")
    assert "中止しました。" in text_of(page.report)
    assert page._carried.isVisible()
    assert len(files(before)) == there

    for number, place in enumerate(places):
        page.put_into(place)
        page._install.click()
        user.wait("the setup", lambda: window._job is None, 900)
        user.look(f"moved-{number}")
        # The address of this machine is shared with others, so now and then a model has to be asked for twice.
        assert "失敗" not in "\n".join(
            line for line in text_of(page.report).splitlines() if "429" not in line
        )
        assert not install.missing(window._config)
        after = window._config.folders
        assert after.speech.is_relative_to(place) and after.usual_models.is_relative_to(place)
        assert len(files(after)) >= there
        assert not files(before)
        # It is known to Windows where it is, so it stays there, and no second one is fetched.
        assert services.ollama_program(window._config) == program
        before = after


def test_a_spoken_conversation(user: User, monkeypatch: pytest.MonkeyPatch) -> None:
    gaps = []
    fill = audio.Loudspeaker._fill

    def watched(self: audio.Loudspeaker, *how: object) -> None:
        gaps.extend([time.strftime("%X")] if how[-1] else [])
        fill(self, *how)  # type: ignore[arg-type]

    monkeypatch.setattr(audio.Loudspeaker, "_fill", watched)
    window = user._window
    window.begin()
    user.wait("the greeting", lambda: user.state == "話しています", 180)
    user.wait("the end of the greeting", lambda: user.state == "聞いています", 30)

    user.does(say, "おはよう")
    user.wait("the reply", lambda: ("jarvis", "おはようございます。") in user.seen, 15)
    user.wait("silence", lambda: user.state == "聞いています", 15)

    user.does(say, "富士山の高さを教えて")
    user.wait("the question", lambda: any(t.startswith("富士山の高さ") for _, t in user.seen), 15)
    user.wait("the voice", lambda: user.state == "話しています", 30)
    user.wait("the answer", lambda: [kind for kind, _ in user.seen[-2:]] == ["jarvis", "jarvis"], 120)
    user.rest(3)
    print("gaps in the voice:", gaps)
    user.look("the-answer")
    QTest.keyClick(window, Qt.Key.Key_Escape, Qt.KeyboardModifier.ShiftModifier)
    user.wait("silence", lambda: user.state == "聞いています", 15)

    window._side._modes.button(1).click()
    user.wait("standby", lambda: user.state == "待機中", 10)
    user.does(clap_twice)
    user.wait("the answer to the claps", lambda: user.seen[-1] == ("jarvis", instant.CALLED), 10)
    user.look("called")
