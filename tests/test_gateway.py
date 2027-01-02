"""What JARVIS may do, what is written down about it, and how it is taken back."""

import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from jarvis import config
from jarvis.core.events import Outcome
from jarvis.core.hands import CannotDo, Deed, Done, Leave, Tool
from jarvis.gateway import gateway as gate
from jarvis.gateway.gateway import Gateway
from jarvis.gateway.record import Record
from jarvis.store import open_store


class Lamp:
    """Something that can be on or off, and a door."""

    can: Sequence[str] = ("照明の操作",)
    cannot: Sequence[str] = ()
    own = True

    def __init__(self) -> None:
        self.on = False
        self.breaks: Exception | None = None

    def grasp(self, text: str) -> Deed | None:
        if text == "ついてる？":
            return Deed("照明を確認する", self._look, "home", looks=True)
        sort = {"つけて": "home", "ドアを開けて": "locks", "爆発させて": "unheard of"}.get(text)
        return Deed(text, self._turn_on, sort, question="よろしいですか。") if sort else None

    async def _turn_on(self) -> Done:
        if self.breaks:
            raise self.breaks
        self.on = True

        async def off() -> Done:
            self.on = False
            return Done("元に戻しました。")

        return Done("つけました。", Deed("元に戻す", off, "home"))

    async def _look(self) -> Done:
        return Done("ついています。" if self.on else "消えています。")

    def concerns(self, text: str) -> bool:
        return "照明" in text

    def tools(self) -> Sequence[Tool]:
        async def use(filled_in: Mapping[str, Any]) -> Deed | str:
            return self.grasp(str(filled_in.get("text"))) or "?"

        return (Tool("lamp", "The lamp", use),)

    def surroundings(self) -> str:
        return "照明: オン" if self.on else "照明: オフ"


@pytest.fixture
def store(home: Path) -> Iterator[sqlite3.Connection]:
    store = open_store(home / "data" / "jarvis.db")
    yield store
    store.close()


@pytest.fixture
def lamp() -> Lamp:
    return Lamp()


@pytest.fixture
def allowed() -> dict[str, Leave]:
    return {"home": Leave.GIVEN, "locks": Leave.ASK}


@pytest.fixture
def gateway(store: sqlite3.Connection, lamp: Lamp, allowed: dict[str, Leave]) -> Gateway:
    gateway = Gateway(Record(store), lambda: allowed, cannot=("買い物",))
    gateway.parts.append(lamp)
    return gateway


async def test_what_the_user_has_decided_holds(
    gateway: Gateway, lamp: Lamp, allowed: dict[str, Leave]
) -> None:
    deed = gateway.grasp("つけて")
    assert deed and deed.leave is Leave.GIVEN
    deed = gateway.grasp("ドアを開けて")
    assert deed and deed.leave is Leave.ASK
    # Even if somebody forgets to ask, nothing happens.
    with pytest.raises(CannotDo, match="確認が取れていない"):
        await gateway.perform(deed, wish="ドアを開けて", agreed=False)
    assert not lamp.on
    allowed["locks"] = Leave.REFUSED
    with pytest.raises(CannotDo, match="しない設定"):
        await gateway.perform(deed, wish="ドアを開けて", agreed=True)
    allowed["locks"] = Leave.ASK
    await gateway.perform(deed, wish="ドアを開けて", agreed=True)
    assert lamp.on
    # What nobody has thought of takes a yes.
    deed = gateway.grasp("爆発させて")
    assert deed and deed.leave is Leave.ASK
    # A tool is no way around it.
    (tool,) = gateway.tools()
    deed = await tool.use({"text": "ドアを開けて"})
    assert isinstance(deed, Deed) and deed.leave is Leave.ASK
    # A deed that claims to be allowed is not believed.
    with pytest.raises(CannotDo):
        await gateway.perform(
            Deed("ドアを開ける", lamp._turn_on, "locks", leave=Leave.GIVEN), wish="", agreed=False
        )


async def test_to_look_takes_no_yes(gateway: Gateway, allowed: dict[str, Leave]) -> None:
    """But what JARVIS is not to touch at all, it does not look at either."""
    allowed["home"] = Leave.ASK
    deed = gateway.grasp("ついてる？")
    assert deed and deed.leave is Leave.GIVEN
    allowed["home"] = Leave.REFUSED
    deed = gateway.grasp("ついてる？")
    assert deed and deed.leave is Leave.REFUSED


async def test_a_deed_may_take_more_care_than_its_kind(gateway: Gateway, lamp: Lamp) -> None:
    deed = Deed("全部消す", lamp._turn_on, "home", leave=Leave.ASK)
    with pytest.raises(CannotDo, match="確認が取れていない"):
        await gateway.perform(deed, wish="", agreed=False)
    assert not lamp.on


async def test_what_was_done_is_written_down(gateway: Gateway, lamp: Lamp) -> None:
    deed = gateway.grasp("つけて")
    assert deed
    await gateway.perform(deed, wish="電気をつけて", agreed=False)
    lamp.breaks = CannotDo("電球が切れています。")
    with pytest.raises(CannotDo):
        await gateway.perform(deed, wish="もう一度", agreed=True)
    look = gateway.grasp("ついてる？")
    assert look
    await gateway.perform(look, wish="ついてる？", agreed=False)
    (failed, can_undo), (done, can_undo_before) = gateway.latest()
    assert (failed.what, failed.wish, failed.agreed, failed.outcome, failed.said) == (
        "つけて",
        "もう一度",
        True,
        Outcome.FAILED,
        "電球が切れています。",
    )
    assert (done.outcome, done.said) == (Outcome.DONE, "つけました。")
    assert (can_undo, can_undo_before) == (False, True)


@pytest.mark.parametrize(
    "text",
    [
        "元に戻して",
        "今のを取り消して",
        "取り消して",
        "さっきの操作を元に戻してください",
        "やっぱりなし",
        "今のなしにして",
    ],
)
async def test_the_last_deed_is_taken_back(gateway: Gateway, lamp: Lamp, text: str) -> None:
    with pytest.raises(CannotDo, match="元に戻せる操作がありません。"):
        gateway.grasp(text)
    deed = gateway.grasp("つけて")
    assert deed
    await gateway.perform(deed, wish="つけて", agreed=False)
    undo = gateway.grasp(text)
    assert undo
    assert (await gateway.perform(undo, wish=text, agreed=False)).said == "元に戻しました。"
    assert not lamp.on
    # Only once
    with pytest.raises(CannotDo):
        gateway.grasp(text)


async def test_only_what_was_done_just_now_is_taken_back(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    deed = gateway.grasp("つけて")
    assert deed
    await gateway.perform(deed, wish="つけて", agreed=False)
    monkeypatch.setattr(gate, "_JUST_NOW", 0.0)
    with pytest.raises(CannotDo):
        gateway.grasp("元に戻して")
    # From the list it still can be.
    ((entry, can_undo),) = gateway.latest()
    assert can_undo and gateway.undo_of(entry.id)


@pytest.mark.parametrize(
    ("text", "understood"),
    [
        ("暗いからつけて", True),
        ("もう寝るので、つけて", True),
        ("ちょっと電話が来たんだけど、 つけて", True),
        # Which lamp is meant may be in there.
        ("寝室が暗いからつけて", False),
        ("暗いから何とかして", False),
        ("つけてくれたから、つけて", False),
    ],
)
def test_why_it_is_wanted_makes_no_difference(gateway: Gateway, text: str, understood: bool) -> None:
    deed = gateway.grasp(text)
    assert (deed is not None and deed.what == "つけて") is understood


def test_all_parts_together(gateway: Gateway) -> None:
    assert (gateway.can, gateway.cannot) == (["照明の操作"], ["買い物"])
    assert gateway.surroundings() == "照明: オフ"
    assert gateway.concerns("照明が") and not gateway.concerns("天気が")
    assert gateway.grasp("富士山の高さは？") is None


def test_a_broken_file_is_put_aside(home: Path) -> None:
    file = home / "data" / "jarvis.db"
    file.parent.mkdir()
    file.write_bytes(b"this is no database" * 100)
    store = open_store(file)
    assert Record(store).latest() == []
    store.close()
    (aside,) = file.parent.glob("jarvis.db.broken-*")
    assert aside.read_bytes().startswith(b"this is no database")


def test_the_record_stays(home: Path) -> None:
    file = home / "data" / "jarvis.db"
    store = open_store(file)
    Record(store).add("つける", "home", "つけて", False, Outcome.DONE, "つけました。")
    store.close()
    store = open_store(file)
    record = Record(store)
    assert [entry.what for entry in record.latest()] == ["つける"]
    record.clear()
    assert record.latest() == []
    store.close()


async def test_what_was_done_in_a_while(
    gateway: Gateway, store: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = 1000.0
    monkeypatch.setattr("jarvis.gateway.record.time.time", lambda: clock)
    deed = gateway.grasp("つけて")
    assert deed
    for late in (False, True, False):
        clock += 60
        await gateway.perform(deed, wish="電気をつけて", agreed=False, late=late)
    assert [(entry.at, entry.late) for entry in gateway.record.since(1120)] == [(1120, True), (1180, False)]
    assert [entry.at for entry in gateway.record.latest()] == [1180, 1120, 1060]


def test_the_settings_for_it(home: Path) -> None:
    file = home / "config.toml"
    file.write_text('[allow]\nlocks = "auto"\n', encoding="utf-8")
    with pytest.raises(config.ConfigError, match=r"allow\.locks に使えるのは ask, never です"):
        config.load()
    file.write_text('[home]\nurl = "homeassistant.local"\n', encoding="utf-8")
    with pytest.raises(config.ConfigError, match=r"home\.url"):
        config.load()
    file.write_text('[home]\nurl = "http://homeassistant.local:8123"\nroom = "リビング"\n', encoding="utf-8")
    assert config.load().home.room == "リビング"
