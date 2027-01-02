"""The setup, when the user wants the big files somewhere else."""

import asyncio
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_moving import BIG, BIG_LIST, SMALL, SMALL_LIST, add, files

from jarvis import install, moving
from jarvis.config import Config, ExpertConfig, MemoryConfig, QuickConfig
from jarvis.downloads import VAD
from jarvis.services import ENGINE
from jarvis.tell import OnProgress

EVERYTHING = [
    f"ollama/{SMALL_LIST}",
    f"ollama/{BIG_LIST}",
    *(f"ollama/blobs/sha256-{blob}" for blob in ("small", "big", "license")),
    *(f"ollama/blobs/sha256-config of {blob}" for blob in ("small", "big")),
    f"speech/{VAD.name}",
    f"voicevox_engine/{ENGINE}",
    "voicevox_engine/engine/日本語.dic",
]


@pytest.fixture(autouse=True)
def nothing_is_fetched(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def nothing(*what: object) -> bool:
        return True

    for step in ("_speech_models", "_ollama", "_language_models", "_voice", "doctor"):
        monkeypatch.setattr(install, step, nothing)
    monkeypatch.setenv("OLLAMA_MODELS", str(home / "usual"))


@pytest.fixture
def another_drive(monkeypatch: pytest.MonkeyPatch) -> None:
    """There it is not enough to give a file another name."""

    def refuse(source: Path, target: Path) -> None:
        raise OSError("another drive")

    monkeypatch.setattr("os.rename", refuse)


@pytest.fixture
def a(home: Path) -> Config:
    """Everything is in this folder."""
    config = Config(
        quick=QuickConfig(model=SMALL),
        expert=ExpertConfig(model=BIG),
        memory=MemoryConfig(model=SMALL),
        models_path=str(home / "a"),
    )
    folders = config.folders
    folders.speech.mkdir(parents=True)
    with (folders.speech / VAD.name).open("wb") as file:
        file.truncate(VAD.size)
    (folders.voicevox / "engine").mkdir(parents=True)
    (folders.voicevox / ENGINE).write_text("start")
    (folders.voicevox / "engine" / "日本語.dic").write_text("words")
    add(folders, SMALL_LIST, "small", "license")
    add(folders, BIG_LIST, "big", "license")
    return config


@pytest.mark.parametrize(
    ("place", "kind", "free", "needs_room", "said"),
    [
        ("models", "NTFS", 100, True, ""),
        ("models", "exFAT", 100, True, ""),
        ("models", "NTFS", 15, True, "空きは 15 GB です。"),
        ("models", "NTFS", 15, False, ""),
        ("models", "FAT32", 100, False, "このドライブは FAT32 なので"),
        ("OneDrive - 学校/models", "NTFS", 100, True, "OneDrive の中は避けてください。"),
    ],
)
def test_what_speaks_against_a_folder(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    place: str,
    kind: str,
    free: int,
    needs_room: bool,
    said: str,
) -> None:
    monkeypatch.setattr(
        "psutil.disk_partitions", lambda all: [SimpleNamespace(mountpoint=str(home), fstype=kind)]
    )
    monkeypatch.setattr("shutil.disk_usage", lambda folder: SimpleNamespace(free=free * 10**9))
    trouble = install.trouble(home / place, needs_room=needs_room)
    assert trouble.startswith(said) and bool(trouble) is bool(said)


@pytest.mark.parametrize(
    ("model", "missing", "there"), [(BIG, False, True), (BIG, True, False), ("another:9b", False, False)]
)
def test_whether_something_big_is_left_to_fetch(
    a: Config, monkeypatch: pytest.MonkeyPatch, model: str, missing: bool, there: bool
) -> None:
    monkeypatch.setattr(install, "missing", lambda config: missing)
    assert install.all_there(replace(a, expert=ExpertConfig(model=model))) is there


def test_a_drive_that_is_not_there(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    monkeypatch.setattr(Path, "is_dir", lambda path: False)
    assert install.trouble(home / "models") == "この場所は使えません。"


class BrokenOff:
    """The user ends it after so many files."""

    def __init__(self, after: int) -> None:
        self._left = after
        self.reached, self.ended = threading.Event(), threading.Event()

    def say(self, *what: object) -> None:
        pass

    ask = step = show = say

    @contextmanager
    def progress(self, what: str, unit: str = "MB") -> Iterator[OnProgress]:
        def go_on(done: int, size: int) -> None:
            self._left -= 1
            if not self._left:
                self.reached.set()
                self.ended.wait(10)

        yield go_on


async def broken_off(config: Config, *, after: int) -> None:
    tell = BrokenOff(after)
    setup = asyncio.create_task(install.install(config, tell, tidy=True))
    assert await asyncio.to_thread(tell.reached.wait, 10)
    setup.cancel()
    await asyncio.sleep(0.01)
    tell.ended.set()
    with pytest.raises(asyncio.CancelledError):
        await setup


def leave(old: Config, new: Path) -> Config:
    install.leave(old.models_path)
    return replace(old, models_path=str(new))


@pytest.mark.parametrize("after", [1, 3, 5, 9])
async def test_a_move_that_is_broken_off_goes_on(
    home: Path, a: Config, another_drive: None, after: int
) -> None:
    assert files(home / "a") == sorted(EVERYTHING)
    b = leave(a, home / "b")
    whole = moving.size_of(install.to_carry(b))
    await broken_off(b, after=after)
    # Up to the end, everything is where it was.
    assert files(home / "a") == sorted(EVERYTHING)

    # Another day
    assert 0 < moving.size_of(install.to_carry(b)) < whole or after == 1
    assert await install.install(b, tidy=True)
    assert files(home / "b") == sorted(EVERYTHING)
    assert not (home / "a").exists()
    assert not install.to_carry(b)
    assert not install._left_places()


async def test_whoever_changes_their_mind_has_to_fetch_nothing(
    home: Path, a: Config, another_drive: None
) -> None:
    b = leave(a, home / "b")
    await broken_off(b, after=6)
    c = leave(b, home / "c")
    assert await install.install(c, tidy=True)
    assert files(home / "c") == sorted(EVERYTHING)
    assert not (home / "a").exists()

    # Back again, and on the same drive as before.
    again = leave(c, home / "a")
    assert await install.install(again, tidy=True)
    assert files(home / "a") == sorted(EVERYTHING)
    assert not (home / "c").exists()


@pytest.mark.parametrize("tidy", [True, False])
async def test_the_models_in_the_usual_place_stay_with_whoever_uses_them(
    home: Path, a: Config, tidy: bool
) -> None:
    add(replace(a, models_path="").folders, SMALL_LIST, "small", "license")
    usual = files(home / "usual")
    b = leave(a, home / "b")
    assert await install.install(b, tidy=tidy)
    assert files(home / "b") == sorted(EVERYTHING)
    assert files(home / "usual") == usual
    assert (home / "a").exists() is not tidy
