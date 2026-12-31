"""What happens to the memory while nobody needs JARVIS."""

import asyncio
import os
import sqlite3
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from a_memory import Meant, Reader

from jarvis.core.conversation import Turn
from jarvis.core.events import Source
from jarvis.core.model import ModelError
from jarvis.memory import caretaker as caretakers
from jarvis.memory.caretaker import Caretaker
from jarvis.memory.library import Library, Sort
from jarvis.memory.memory import Memory
from jarvis.memory.notes import Kind
from jarvis.memory.notes import Source as From
from jarvis.memory.shelves import Shelves
from jarvis.store import open_store


class World:
    def __init__(self, store: sqlite3.Connection, papers: Path, own: Path) -> None:
        self.meant = Meant()
        self.library = Library(store, self.meant)
        self.memory = Memory(store, self.library, self.meant)
        self.folders: list[str] = [str(papers)]
        self.shelves = Shelves(self.library, lambda: self.folders, own)
        self.expert = Reader()
        self.busy, self.learns = False, True
        self.told: list[str] = []
        self.caretaker = Caretaker(
            self.memory,
            self.library,
            self.shelves,
            expert=lambda: cast(Any, self.expert),
            busy=lambda: self.busy,
            learns=lambda: self.learns,
            days=lambda: 30,
            tell=self.told.append,
        )

    def talked(self, user: str, reply: str, *, ago: float = 400.0) -> None:
        turn = Turn(len(self.memory.talks.going_on()) + 1, user)
        turn.at = datetime.now() - timedelta(seconds=ago)
        turn.reply, turn.source = reply, Source.EXPERT
        self.memory.keep(turn)

    async def until(self, what: Callable[[], object], seconds: float = 5.0) -> None:
        """Lets the caretaker work until it is so."""
        work = asyncio.create_task(self.caretaker.run())
        try:
            async with asyncio.timeout(seconds):
                while not what():
                    await asyncio.sleep(0.01)
        finally:
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)

    @property
    def texts(self) -> list[str]:
        return [note.text for note in self.memory.notes.all]


@pytest.fixture
def papers(tmp_path: Path) -> Path:
    folder = tmp_path / "書類"
    folder.mkdir()
    return folder


@pytest.fixture
def world(tmp_path: Path, papers: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    for name, seconds in (("_QUIET", 0.0), ("_OVER", 0.0), ("_PAUSE", 0.02)):
        monkeypatch.setattr(caretakers, name, seconds)
    own = tmp_path / "jarvis"
    store = open_store(own / "data" / "jarvis.db")
    yield World(store, papers, own)
    store.close()


# Past talks


async def test_a_talk_is_gone_through_once_it_is_over(world: World) -> None:
    world.talked("コーヒーはブラックが好きなんだよね", "覚えておきます。")
    world.talked("京都の宿、おすすめある？", "三条の町家はいかがですか。")
    world.expert.answers = [
        {"summary": "京都の宿を相談した。", "facts": ["コーヒーはブラックが好き", "京都に住んでいる"]}
    ]
    await world.until(lambda: world.library.count(Sort.TALK))
    # What the user has not said was made up.
    assert world.texts == ["コーヒーはブラックが好き"]
    assert world.memory.notes.all[0].source is From.LEARNED
    assert world.told == ["覚えたこと: コーヒーはブラックが好き"]
    assert world.memory.talks.going_on() == []
    (found, *_) = await world.library.find("京都の宿", (Sort.TALK,))
    assert found.title == "京都の宿を相談した。"


async def test_what_is_known_is_not_learned_twice(world: World) -> None:
    world.memory.notes.add("コーヒーはブラックで飲むのが好き")
    world.talked("コーヒーはブラックが好きなんだよね", "そうですか。")
    world.expert.answers = [{"summary": "好みを話した。", "facts": ["コーヒーはブラックが好き"]}]
    await world.until(lambda: world.library.count(Sort.TALK))
    assert world.texts == ["コーヒーはブラックで飲むのが好き"] and not world.told


async def test_who_does_not_want_that_keeps_only_the_talk(world: World) -> None:
    world.learns = False
    world.talked("コーヒーはブラックが好きなんだよね", "そうですか。")
    await world.until(lambda: world.library.count(Sort.TALK))
    assert not world.texts and not world.expert.asked


async def test_the_expert_is_not_loaded_for_it(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.expert.there = False
    world.talked("コーヒーはブラックが好きなんだよね", "そうですか。")
    with pytest.raises(TimeoutError):
        await world.until(lambda: world.library.count(Sort.TALK), 0.3)
    # After a day nobody waits for it any more.
    monkeypatch.setattr(caretakers, "_TOO_OLD", 300.0)
    await world.until(lambda: world.library.count(Sort.TALK))
    (found, *_) = await world.library.find("コーヒー", (Sort.TALK,))
    assert found.title == "コーヒーはブラックが好きなんだよね"


async def test_a_failure_is_not_tried_again_at_once(world: World) -> None:
    world.expert.answers = [ModelError("out of memory")] * 3
    world.talked("コーヒーはブラックが好きなんだよね", "そうですか。")
    with pytest.raises(TimeoutError):
        await world.until(lambda: world.library.count(Sort.TALK), 0.3)
    assert len(world.expert.asked) == 1


async def test_whoever_needs_jarvis_comes_first(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    given_up = []

    async def forever(*_: object, **__: object) -> str:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            given_up.append(True)
            raise
        return ""

    monkeypatch.setattr(world.expert, "fill_in", forever)
    monkeypatch.setattr(caretakers, "_QUIET", 0.2)
    world.caretaker._last -= 1
    world.talked("コーヒーはブラックが好きなんだよね", "そうですか。")
    asyncio.get_running_loop().call_later(0.1, world.caretaker.disturb)
    await world.until(lambda: given_up)
    assert len(world.memory.talks.going_on()) == 1


async def test_nothing_is_done_while_the_expert_works(world: World) -> None:
    world.busy = True
    world.talked("コーヒーはブラックが好きなんだよね", "そうですか。")
    note = world.memory.notes.add("猫の名前はモモ")
    # Only what was told just now has to be understood at once.
    await world.until(lambda: note.id in world.memory._vectors())
    assert world.library.count(Sort.TALK) == 0


async def test_old_talks_are_cleared_away(world: World) -> None:
    world.library.put(Sort.TALK, "1", "昔の話", ["持ち主: やあ"], stamp="", at=time.time() - 40 * 86400)
    world.library.put(Sort.TALK, "2", "最近の話", ["持ち主: やあ"], stamp="", at=time.time() - 20 * 86400)
    await world.until(lambda: world.library.count(Sort.TALK) == 1)
    assert list(world.library.stamps(Sort.TALK)) == ["2"]


# Documents


async def test_documents_are_taken_in_and_kept_up_to_date(world: World, papers: Path) -> None:
    (papers / "就業規則.txt").write_text(
        "有給休暇は、休む日の3日前までに申請します。\n\n休憩は1時間です。", "utf-8"
    )
    (papers / "車").mkdir()
    (papers / "車" / "車検.md").write_text("車のナンバーは 12-34 です。", "utf-8")
    # Not to be read: a program, a key, something empty, and a picture that calls itself a PDF
    (papers / "calc.py").write_text("print(1)", "utf-8")
    (papers / "id_rsa").write_text("secret", "utf-8")
    (papers / "空.txt").write_text("", "utf-8")
    (papers / "写真.pdf").write_bytes(b"\x89PNG")
    await world.until(lambda: world.library.count(Sort.FILE) == 2 and not world.library.waiting)
    assert (world.shelves.count, world.shelves.left) == (2, 0)
    found = await world.library.find("有給はいつまでに申請する？", (Sort.FILE,))
    assert found[0].title == "書類/就業規則.txt" and "3日前" in found[0].text

    rules = papers / "就業規則.txt"
    rules.write_text("有給休暇は、休む日の5日前までに申請します。", "utf-8")
    os.utime(rules, (time.time() + 5, time.time() + 5))
    (papers / "車" / "車検.md").unlink()
    world.caretaker.look_again()
    await world.until(lambda: world.library.count(Sort.FILE) == 1 and world.shelves.left == 0)
    (found_now, *_) = await world.library.find("有給の申請", (Sort.FILE,))
    assert "5日前" in found_now.text

    world.folders = []
    world.caretaker.look_again()
    await world.until(lambda: world.library.count(Sort.FILE) == 0)


async def test_the_expert_looks_into_the_documents(world: World, papers: Path) -> None:
    assert world.shelves.tools() == () and world.shelves.can == ()
    (papers / "就業規則.txt").write_text("有給休暇は、3日前までに申請します。", "utf-8")
    await world.until(lambda: world.shelves.count == 1 and not world.library.waiting)
    (tool,) = world.shelves.tools()
    assert world.shelves.can and tool.outside
    deed = await tool.use({"about": "有給の申請はいつまで"})
    assert not isinstance(deed, str) and deed.looks and deed.outside
    assert (await deed.do()).said == "【書類/就業規則.txt】\n有給休暇は、3日前までに申請します。"
    nothing = await tool.use({"about": "猫の名前"})
    assert not isinstance(nothing, str)
    assert "見つかりませんでした" in (await nothing.do()).said
    assert isinstance(await tool.use({}), str)


@pytest.mark.parametrize(
    "said",
    [
        "就業規則に有給のこと、何て書いてある？",
        "冷蔵庫の説明書で、エラーE5を調べて",
        "契約書に解約の条件は載ってる？",
    ],
)
async def test_what_is_about_documents_takes_the_tools(world: World, papers: Path, said: str) -> None:
    assert not world.shelves.concerns(said)
    (papers / "就業規則.txt").write_text("有給休暇は、3日前までに申請します。", "utf-8")
    await world.until(lambda: world.shelves.count)
    assert world.shelves.concerns(said) and not world.shelves.concerns("富士山は何メートル？")


async def test_another_model_has_to_read_everything_again(world: World, home: Path) -> None:
    world.memory.notes.add("猫の名前はモモ", Kind.FACT)
    world.library.put(Sort.RESEARCH, "1", "猫", ["猫の話"], stamp="", at=0.0)
    await world.until(lambda: world.memory._vectors() and not world.library.waiting)
    store = world.library._store
    Library(store, world.meant)
    assert world.memory._vectors()

    class Other(Meant):
        name = "another"

    Library(store, Other())
    assert not world.memory._vectors() and world.library.waiting == 1
