"""A computer that is only played: its apps and windows, its sound, its recycle bin and its power switch."""

import shutil
from collections.abc import Sequence
from pathlib import Path

import pytest

from jarvis.core.hands import CannotDo, Deed, Done
from jarvis.pc import bin, desk, media, sound, windows
from jarvis.pc.apps import Apps
from jarvis.pc.media import Button, Playing
from jarvis.pc.sound import Level
from jarvis.pc.windows import Window

APPS = {
    "Google Chrome": "Chrome",
    "Discord": "com.squirrel.Discord.Discord",
    "メモ帳": "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App",
    "電卓": "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App",
    "Visual Studio Code": "Microsoft.VisualStudioCode",
    "Spotify": "Spotify",
    "Spotify をアンインストール": "uninstall",
    "設定": "windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel",
}


class Played:
    """What there is on it, and what has been done to it."""

    def __init__(self, folder: Path) -> None:
        self.windows: list[Window] = []
        # These ask whether to save when they are to be closed.
        self.unsaved: set[int] = set()
        self.minimised: set[int] = set()
        self.started: list[str] = []
        self.pressed: list[tuple[str, ...]] = []
        self.loud = Level(40)
        self.of_apps: dict[str, Level] = {}
        self.playing: list[Playing] = []
        self.dark = False
        self.switched: list[str] = []
        self.shutdowns: list[tuple[str, ...]] = []
        self.thrown_away: dict[Path, Path] = {}
        self._bin = folder / "the bin"

    def opens(self, program: str, maker: str, title: str = "") -> Window:
        """Another window, in front of all others."""
        window = Window(
            len(self.windows) + 100, title or maker, 4_000_000 + len(self.windows), program, maker
        )
        self.windows.insert(0, window)
        return window

    def close(self, window: Window) -> None:
        if window.handle not in self.unsaved:
            self.windows.remove(window)

    def show(self, window: Window) -> bool:
        self.windows.sort(key=lambda other: other != window)
        self.minimised.discard(window.handle)
        return True

    def recycle(self, paths: Sequence[Path]) -> None:
        for path in paths:
            self._bin.mkdir(exist_ok=True)
            self.thrown_away[path] = self._bin / f"{len(self.thrown_away)} {path.name}"
            shutil.move(path, self.thrown_away[path])

    def put_back(self, path: Path) -> None:
        if path not in self.thrown_away:
            raise CannotDo("ごみ箱にもうありません。")
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(self.thrown_away.pop(path), path)

    def set_app(self, program: str, to: Level) -> None:
        self.of_apps[program] = to

    async def now(self) -> list[Playing]:
        return self.playing

    async def press_button(self, button: Button) -> bool:
        self.pressed.append((button.value,))
        return bool(self.playing)

    async def shutdown(self, *arguments: str) -> None:
        self.shutdowns.append(arguments)


@pytest.fixture
def pc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Played:
    pc = Played(tmp_path)

    def set_level(to: Level) -> None:
        pc.loud = to

    def make_dark(dark: bool) -> None:
        pc.dark = dark

    for name, does in {
        "windows": lambda: list(pc.windows),
        "in_front": lambda: pc.windows[0].handle if pc.windows else 0,
        "is_there": lambda window: window in pc.windows,
        "close": pc.close,
        "show": pc.show,
        "minimise": lambda window: pc.minimised.add(window.handle),
        "restore": lambda window: pc.minimised.discard(window.handle),
        "start": pc.started.append,
        "press": lambda *keys: pc.pressed.append(keys),
        "recycle": pc.recycle,
        "in_the_bin": lambda: (len(pc.thrown_away), 1536 * len(pc.thrown_away)),
        "empty_the_bin": pc.thrown_away.clear,
        "is_dark": lambda: pc.dark,
        "make_dark": make_dark,
        "lock": lambda: pc.switched.append("lock"),
        "turn_screen_off": lambda: pc.switched.append("screen off"),
        "sleep": lambda: pc.switched.append("sleep"),
    }.items():
        monkeypatch.setattr(windows, name, does)
    monkeypatch.setattr(bin, "put_back", pc.put_back)
    monkeypatch.setattr(sound, "level", lambda: pc.loud)
    monkeypatch.setattr(sound, "set_level", set_level)
    monkeypatch.setattr(sound, "of_apps", lambda: dict(pc.of_apps))
    monkeypatch.setattr(sound, "set_app", pc.set_app)
    monkeypatch.setattr(media, "now", pc.now)
    monkeypatch.setattr(media, "press", pc.press_button)
    monkeypatch.setattr(desk, "_shutdown", pc.shutdown)
    monkeypatch.setattr(desk, "_LAST_WORDS", 0.05)
    return pc


def apps() -> Apps:
    apps = Apps(lambda script: [{"Name": name, "AppID": id} for name, id in APPS.items()])
    apps.look()
    return apps


async def do(deed: Deed | str | None) -> Done:
    """Does it, whether it takes a yes or not."""
    assert isinstance(deed, Deed), deed
    return await deed.do()


async def undo(done: Done) -> str:
    assert done.undo
    return (await done.undo.do()).said
