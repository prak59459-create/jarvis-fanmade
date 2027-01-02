"""The link to the iPad, with a client that does what the app on the iPad does."""

import asyncio
import json
import ssl
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, WebSocketException

from jarvis import config, firewall, keys
from jarvis.core.events import (
    Aside,
    Asking,
    Errand,
    Errands,
    EventBus,
    Experts,
    IpadsConnected,
    JarvisSaid,
    LookedUp,
    MicrophoneTurned,
    Opinion,
    Panel,
    PartLookedUp,
    Preferred,
    Problem,
    Rings,
    Source,
    State,
    StateChanged,
    Talking,
    UserSaid,
    WaitsForYes,
)
from jarvis.ipad import pairing, server, terminal
from jarvis.ipad.board import Board
from jarvis.ipad.server import Door
from jarvis.voice.sound import Samples

CODE = "ABCDEFGHJKMNPQRSTVWXYZ012"


def texts(board: Board) -> list[tuple[str, str, list[str]]]:
    return [(e["kind"], e["name"], [p["text"] for p in e["parts"]]) for e in board.everything()["entries"]]


def test_what_is_said_is_put_together_as_in_the_window() -> None:
    board = Board()
    news = [
        board.take(event)
        for event in (
            UserSaid(1, "PythonでHello", True),
            JarvisSaid(1, "はい、作成します。", Source.INSTANT),
            Asking(1, "Groq", False),
            JarvisSaid(1, "こうです。", Source.EXPERT, by="Groq"),
            JarvisSaid(1, "短いです。", Source.EXPERT, first=False, by="Groq", new_line=False),
            JarvisSaid(1, "print('Hello')", Source.EXPERT, first=False, by="Groq", code=True),
            JarvisSaid(1, "print('World')", Source.EXPERT, first=False, by="Groq", code=True),
            JarvisSaid(1, "- See you.", Source.EXPERT, first=False, by="Groq"),
            JarvisSaid(1, "Bye.", Source.EXPERT, first=False, by="Groq", new_line=False),
            LookedUp(1, (("Python", "https://python.org"), ("", "https://example.com"))),
            Opinion(1, "Gemini", "同じです。"),
            Opinion(1, "Gemini", "違います。", reconsidered=True),
            Asking(1, "Groq", True, "値段の動き"),
            PartLookedUp(1, "値段の動き", "Groq", "- 下がった", (("店の例", "https://example.com"),)),
            PartLookedUp(1, "色の種類"),
            Problem("上限です。"),
            Aside("覚えました: コーヒーは無糖"),
        )
    ]
    assert texts(board) == [
        ("user", "", ["PythonでHello"]),
        ("jarvis", "JARVIS", ["はい、作成します。"]),
        ("aside", "", ["Groq に質問を送りました"]),
        (
            "jarvis",
            "JARVIS（Groq）",
            ["こうです。短いです。", "print('Hello')\nprint('World')", "- See you. Bye."],
        ),
        ("opinion", "Gemini の答え", ["同じです。"]),
        ("opinion", "Gemini の見直した答え", ["違います。"]),
        ("aside", "", ["「値段の動き」を Groq で調べています…"]),
        ("opinion", "値段の動き", ["- 下がった"]),
        ("opinion", "色の種類", ["（調べられませんでした）"]),
        ("problem", "", ["上限です。"]),
        ("aside", "", ["覚えました: コーヒーは無糖"]),
    ]
    answer = board.everything()["entries"][3]
    assert [part["code"] for part in answer["parts"]] == [False, True, False]
    assert answer["pages"] == [
        ("Python", "https://python.org"),
        ("https://example.com", "https://example.com"),
    ]
    assert board.everything()["entries"][7]["pages"] == [("店の例", "https://example.com")]
    # Only what is new is told while an answer grows.
    assert news[4] == {"more": {"id": 4, "text": "短いです。", "code": False}}
    assert news[6] == {"more": {"id": 4, "text": "\nprint('World')", "code": True}}


def test_old_words_make_room() -> None:
    board = Board()
    for number in range(250):
        board.take(UserSaid(number, f"{number}", False))
        board.take(JarvisSaid(number, "はい。", Source.INSTANT))
    assert len(board.everything()["entries"]) == 100
    assert texts(board)[-2] == ("user", "", ["249"])
    assert len(board._replies) == len(board._answers) == 50


def test_what_goes_on() -> None:
    now = 100.0
    board = Board(lambda: now)
    assert not board.lively
    for event in (
        StateChanged(State.THINKING),
        MicrophoneTurned("open"),
        WaitsForYes(True),
        Experts("gemma", (("groq", "Groq"),)),
        Preferred("groq"),
        Errands(
            (Errand(1, "調べて", State.SEARCHING, "Groq", 90.0), Errand(2, "書いて", State.IDLE, "", 97.5))
        ),
    ):
        assert board.take(event)
    assert board.take(IpadsConnected(1)) == {}
    seen = board.everything()
    assert seen["state"] == {"doing": "THINKING", "talking": False, "microphone": "open", "asks": True}
    assert seen["experts"] == {"here": "gemma", "services": [["groq", "Groq"]], "first": "groq"}
    assert seen["tasks"] == [
        {"id": 1, "title": "調べて", "doing": "SEARCHING", "who": "Groq", "seconds": 10.0},
        {"id": 2, "title": "書いて", "doing": "IDLE", "who": "", "seconds": 2.5},
    ]
    assert board.lively


class Host:
    """JARVIS, as far as the iPad is concerned."""

    def __init__(self) -> None:
        self.done: list[object] = []
        self.heard: list[Samples] = []

    def say(self, text: str) -> None:
        self.done.append(text)

    def listen(self, sound: Samples) -> None:
        self.heard.append(sound)

    def overhear(self, now: bool) -> None:
        self.done.append(("overhear", now))

    def quiet(self) -> bool:
        self.done.append("quiet")
        return True

    async def halt(self) -> None:
        self.done.append("halt")

    def put_off(self, seconds: float) -> None:
        self.done.append(("put off", seconds))

    async def add_rule(self, text: str) -> None:
        self.done.append(("add", text))

    def drop_rule(self, number: int) -> None:
        self.done.append(("drop", number))

    def pause_rule(self, number: int, now: bool) -> None:
        self.done.append(("pause", number, now))

    def hush(self, now: bool) -> None:
        self.done.append(("hush", now))

    def allow_again(self, about: str) -> None:
        self.done.append(("again", about))

    def turn_microphone(self, mode: str) -> None:
        self.done.append(("microphone", mode))

    def choose(self, wish: str) -> bool:
        self.done.append(("choose", wish))
        return True

    def touch(self, id: str, action: str, value: object, agreed: bool) -> None:
        self.done.append(("touch", id, action, value, agreed))

    def plan(self, plans: list[Any] | None) -> None:
        self.done.append(("plan", plans))

    def levels(self) -> tuple[float, float]:
        return -41.6, -120.0

    async def load(self) -> dict[str, Any]:
        return {"cpu": 12.5}


class Ipad:
    """What the app knows."""

    def __init__(self, link: ClientConnection) -> None:
        self.link = link

    async def next(self, what: str) -> Any:
        """The next news of this kind. The others are passed over."""
        async with asyncio.timeout(5):
            while what not in (news := json.loads(await self.link.recv())):
                pass
        return news[what]

    async def wants(self, **wish: Any) -> None:
        await self.link.send(json.dumps(wish))


def unlocked(code: str, who: str = "jarvis") -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    context.set_ciphers("PSK")
    context.set_psk_client_callback(lambda hint: (who, pairing.key(code)))
    return context


class House:
    def __init__(self) -> None:
        self.bus, self.host = EventBus(), Host()
        self.connected: list[int] = []
        self.bus.subscribe(
            lambda event: self.connected.append(event.count) if isinstance(event, IpadsConnected) else None
        )
        self.door = Door(self.bus, self.host)

    @asynccontextmanager
    async def ipad(self, code: str = CODE, **how: str) -> AsyncIterator[Ipad]:
        async with connect(
            f"wss://127.0.0.1:{self.door.port}/", ssl=unlocked(code, **how), proxy=None
        ) as link:
            yield Ipad(link)


@pytest.fixture
async def house() -> AsyncIterator[House]:
    house = House()
    opened = asyncio.create_task(house.door.open(CODE, 0))
    async with asyncio.timeout(5):
        while not hasattr(house.door, "port"):
            await asyncio.sleep(0.001)
    yield house
    opened.cancel()
    await asyncio.gather(opened, return_exceptions=True)


async def until(true: Any) -> None:
    async with asyncio.timeout(5):
        while not true():
            await asyncio.sleep(0.001)


async def test_the_ipad_sees_what_was_there_before_and_what_comes(house: House) -> None:
    house.bus.publish(UserSaid(1, "おはよう", True))
    house.bus.publish(Panel("weather", {"words": "晴れ"}))
    async with house.ipad() as ipad:
        everything = json.loads(await ipad.link.recv())
        assert everything["hello"]["protocol"] == 1
        assert everything["hello"]["addresses"][-1].endswith(".local")
        assert abs(everything["hello"]["clock"] - time.time()) < 5
        assert everything["entries"][0]["parts"] == [{"text": "おはよう", "code": False}]
        assert everything["weather"] == {"words": "晴れ"}
        assert everything["state"]["doing"] == "IDLE"
        house.bus.publish(StateChanged(State.SEARCHING))
        assert (await ipad.next("state"))["doing"] == "SEARCHING"
        house.bus.publish(JarvisSaid(1, "おはようございます。", Source.INSTANT))
        assert (await ipad.next("entry"))["parts"][0]["text"] == "おはようございます。"
        assert await ipad.next("computer") == {"cpu": 12.5}
        house.bus.publish(Talking(True))
        assert await ipad.next("levels") == [-42, -120]
        assert everything["rings"] == {"tone": "", "text": "", "later": 0}
        house.bus.publish(Rings("alarm", "7時です。", 300))
        assert await ipad.next("rings") == {"tone": "alarm", "text": "7時です。", "later": 300}
        assert house.connected == [1]
    await until(lambda: house.connected == [1, 0])


async def test_what_the_ipad_can_do(house: House) -> None:
    async with house.ipad() as ipad:
        await ipad.wants(say="今何時")
        await ipad.wants(do="quiet")
        await ipad.wants(do="stop")
        await ipad.wants(microphone="standby")
        await ipad.wants(prefer="gemini")
        await ipad.wants(home={"id": "light.bed", "action": "set_brightness", "value": 40})
        await ipad.wants(home={"id": "lock.entrance", "action": "unlock", "agreed": True})
        await ipad.wants(agenda=[{"title": "映画"}])
        await ipad.wants(agenda=None)
        await ipad.wants(put_off=300)
        await ipad.wants(later={"add": "平日の7時に起こして"})
        await ipad.wants(later={"pause": 3, "now": True})
        await ipad.wants(later={"drop": 3})
        await ipad.wants(suggest={"hush": True})
        await ipad.wants(suggest={"again": "downloads"})
        # A model of any name would be loaded, and so on.
        for unknown in (
            "nonsense",
            "[1]",
            '{"prefer": "llama3"}',
            '{"microphone": "loud"}',
            '{"say": " "}',
            '{"put_off": 1e9}',
            '{"later": {"drop": "all"}}',
            '{"later": {"add": ""}}',
            '{"suggest": {"hush": "yes"}}',
        ):
            await ipad.link.send(unknown)
        await ipad.wants(say="おわり")
        await until(lambda: "おわり" in house.host.done)
    assert house.host.done == [
        "今何時",
        "quiet",
        "halt",
        ("microphone", "standby"),
        ("choose", "gemini"),
        ("touch", "light.bed", "set_brightness", 40, False),
        ("touch", "lock.entrance", "unlock", None, True),
        ("plan", [{"title": "映画"}]),
        ("plan", None),
        ("put off", 300),
        ("add", "平日の7時に起こして"),
        ("pause", 3, True),
        ("drop", 3),
        ("hush", True),
        ("again", "downloads"),
        "おわり",
    ]


async def test_the_voice_that_the_ipad_hears(house: House) -> None:
    async with house.ipad() as ipad:
        # Sound without a beginning is not kept.
        await ipad.link.send(b"\x00\x40")
        await ipad.wants(voice="begin")
        await ipad.link.send(np.array([0, 16384], "<i2").tobytes())
        await ipad.link.send(np.array([-32768], "<i2").tobytes() + b"\x01")
        await ipad.wants(voice="end")
        await until(lambda: house.host.heard)
        await ipad.wants(voice="begin")
        await ipad.wants(voice="cancel")
        await ipad.wants(voice="begin")
        await until(lambda: house.host.done.count(("overhear", True)) == 3)
    # Whoever leaves in the middle of a word leaves no deaf JARVIS behind.
    await until(lambda: house.host.done.count(("overhear", False)) == 3)
    (heard,) = house.host.heard
    assert heard.tolist() == [0.0, 0.5, -1.0]
    assert heard.dtype == np.float32
    assert house.host.done[:2] == ["quiet", ("overhear", True)]


async def test_nobody_comes_in_without_the_code(house: House) -> None:
    for code, who in ((CODE[:-1] + "3", "jarvis"), (CODE, "somebody")):
        with pytest.raises((OSError, WebSocketException, EOFError)):
            async with house.ipad(code, who=who):
                pass
    with pytest.raises((OSError, WebSocketException, EOFError)):
        async with connect(f"ws://127.0.0.1:{house.door.port}/", proxy=None):
            pass
    assert house.connected == []


async def test_too_many_ipads(house: House) -> None:
    async with house.ipad(), house.ipad(), house.ipad(), house.ipad():
        await until(lambda: house.door.visitors == 4)
        async with house.ipad() as fifth:
            with pytest.raises(ConnectionClosed) as closed:
                await fifth.link.recv()
    # By this number the app knows why.
    assert closed.value.rcvd and closed.value.rcvd.code == 4000


async def test_nobody_keeps_the_door_from_closing() -> None:
    house = House()
    opened = asyncio.create_task(house.door.open(CODE, 0))
    await until(lambda: hasattr(house.door, "port"))
    async with house.ipad() as ipad:
        await ipad.next("state")
        opened.cancel()
        async with asyncio.timeout(5):
            await asyncio.gather(opened, return_exceptions=True)
            with pytest.raises(ConnectionClosed) as closed:
                while True:
                    await ipad.link.recv()
    # "Going away": the app then waits for JARVIS to come back.
    assert closed.value.rcvd and closed.value.rcvd.code == 1001


async def test_nobody_talks_forever(house: House, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "_LONGEST", 1)
    async with house.ipad() as ipad:
        await ipad.wants(voice="begin")
        for _ in range(5):
            await ipad.link.send(bytes(16000))
        await ipad.wants(voice="end")
        await until(lambda: house.host.heard)
    assert len(house.host.heard[0]) == 16000


def test_the_code(monkeypatch: pytest.MonkeyPatch) -> None:
    kept: dict[str, str] = {}
    monkeypatch.setattr(keys, "_read", kept.get)
    monkeypatch.setattr(keys, "_write", kept.__setitem__)
    assert pairing.code() is None
    first = pairing.new_code()
    assert pairing.code() == first == pairing.invitation(1234).code
    assert len(first) == 25
    assert pairing.new_code() != first
    # What somebody types who mistakes a 0 for an O, and so on.
    assert pairing.tidy("abcde-fgh1k mno0q") == pairing.tidy("ABCDE-FGHIK MNOOQ") == "ABCDEFGH1KMN00Q"
    monkeypatch.setenv("JARVIS_IPAD_CODE", "abcde-fghjk")
    assert pairing.code() == "ABCDEFGHJK"


def test_the_link_for_the_camera() -> None:
    link = pairing.Invitation("わたしのPC", ("192.168.1.5", "pc.local"), 11437, CODE).link
    assert link == (
        "jarvis-fanmade://pair?name=%E3%82%8F%E3%81%9F%E3%81%97%E3%81%AEPC&port=11437"
        f"&code={CODE}&host=192.168.1.5&host=pc.local"
    )
    assert pairing.Invitation("", (), 1, CODE).readable_code == "ABCDE-FGHJK-MNPQR-STVWX-YZ012"


def test_the_key_never_changes() -> None:
    """The app on the iPad makes the same one, and has a test for the same example."""
    known = "ab2c16f0bd6552fe9ac923d7ae7dbbefabcf1ec360a491e0581fbf8f2791ac38"
    assert pairing.key("ABCDEFGHJKMNPQRSTVWXYZ012").hex() == known


def test_the_ipad_in_the_terminal(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    kept: dict[str, str] = {}
    let_through: list[int] = []
    monkeypatch.setattr(keys, "_read", kept.get)
    monkeypatch.setattr(keys, "_write", kept.__setitem__)
    monkeypatch.setattr(firewall, "is_open", lambda port: port in let_through)
    monkeypatch.setattr(firewall, "open_up", let_through.append)
    assert terminal.choose(None)
    assert "つながないようになっています" in capsys.readouterr().out
    assert terminal.choose("on")
    assert config.load().ipad.use
    assert let_through == [11437]
    (code,) = kept.values()
    told = capsys.readouterr().out
    assert f"コード: {code[:5]}-" in told
    assert "▀" in told
    assert terminal.choose("new")
    assert list(kept.values()) != [code]
    assert terminal.choose("off")
    assert not config.load().ipad.use
