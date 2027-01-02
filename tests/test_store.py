"""The file in which JARVIS keeps what it knows, when something is wrong with it or with the disk."""

import os
import sqlite3
from pathlib import Path

import pytest

from jarvis import disk, store
from jarvis.core.hands import CannotDo, Deed, Done, Leave
from jarvis.gateway.gateway import Gateway
from jarvis.gateway.record import Record
from jarvis.memory.notes import Kind, Notes, Source
from jarvis.store import Broken, Store, open_store


@pytest.fixture
def file(home: Path) -> Path:
    return home / "data" / "jarvis.db"


def fill_up(store: Store) -> None:
    """From now on it can't grow any more, as if the disk was full."""
    (pages,) = store.execute("PRAGMA page_count").fetchone()
    store.execute(f"PRAGMA max_page_count = {pages}")


LONG = "長いこと" * 20_000


def test_what_is_no_database_is_told_apart(file: Path) -> None:
    file.parent.mkdir()
    file.write_bytes(b"this is no database" * 100)
    with pytest.raises(Broken):
        open_store(file)
    # Nobody has touched it.
    assert file.read_bytes().startswith(b"this is no database")


def test_a_damaged_page_is_found_at_once(file: Path) -> None:
    there = open_store(file)
    for number in range(200):
        Notes(there).add(f"{number} 番目のこと", Kind.FACT, Source.SAID)
    there.close()
    content = bytearray(file.read_bytes())
    content[len(content) // 2 : len(content) // 2 + 6000] = os.urandom(6000)
    file.write_bytes(content)
    with pytest.raises(Broken):
        open_store(file)


def test_a_file_in_use_is_not_damaged(file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    open_store(file).close()
    other = sqlite3.connect(file, isolation_level=None)
    other.execute("PRAGMA locking_mode = EXCLUSIVE")
    other.execute("BEGIN EXCLUSIVE")
    monkeypatch.setattr(store.Store, "__init__", _hasty)
    with pytest.raises(sqlite3.OperationalError) as caught:
        open_store(file)
    assert not isinstance(caught.value, Broken) and not store.is_damage(caught.value)
    other.close()
    open_store(file).close()


def _hasty(self: Store, *arguments: object, **more: object) -> None:
    """Does not wait for the other program as long as usual."""
    sqlite3.Connection.__init__(self, *arguments, **{**more, "timeout": 0.01})  # type: ignore[arg-type]
    self.row_factory = sqlite3.Row
    self.complain = print


def test_it_goes_on_if_nothing_can_be_noted(file: Path) -> None:
    there = open_store(file)
    record = Record(there)
    complaints: list[str] = []
    there.complain = complaints.append
    fill_up(there)
    assert record.add(LONG, "home", "つけて", False, "done", "つけました。") == 0  # type: ignore[arg-type]
    assert record.add(LONG, "home", "消して", False, "done", "消しました。") == 0  # type: ignore[arg-type]
    # It is said once, and not with every sentence.
    assert complaints == ["ディスクがいっぱいで、何も書き込めません。空きを作ってください。"]
    assert record.latest() == []
    there.close()


async def test_what_the_user_wants_kept_is_not_lost_in_silence(file: Path) -> None:
    there = open_store(file)
    fill_up(there)

    async def do() -> Done:
        for number in range(1000):
            Notes(there).add(f"{number} 番目のこと", Kind.FACT, Source.SAID)
        return Done("覚えました。")

    with pytest.raises(CannotDo, match="ディスクがいっぱい"):
        await Gateway(Record(there), dict).perform(
            Deed("覚える", do, leave=Leave.GIVEN), wish="覚えて", agreed=False
        )
    there.close()


# Files


def test_a_file_is_written_as_a_whole_or_not_at_all(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = home / "config.toml"
    disk.write(file, "first")

    def cut(*_: object) -> None:
        raise OSError("the power is gone")

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", cut)
        with pytest.raises(OSError, match="the power"):
            disk.write(file, "second")
    assert file.read_text() == "first"
    disk.write(file, "third")
    assert file.read_text() == "third" and [one.name for one in home.iterdir()] == ["config.toml"]


def test_a_file_that_is_being_read_is_waited_for(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = home / "config.toml"
    monkeypatch.setattr(disk, "_PAUSE", 0.0)
    replace, refused = Path.replace, [2]

    def refuse(self: Path, target: Path) -> Path:
        if refused[0]:
            refused[0] -= 1
            raise PermissionError("the virus scanner has it")
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", refuse)
    disk.write(file, b"content")
    assert file.read_bytes() == b"content"
    refused[0] = 100
    with pytest.raises(PermissionError):
        disk.write(file, b"more")
    assert file.read_bytes() == b"content"
