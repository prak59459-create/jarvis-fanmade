"""A household that lives with JARVIS, day after day, in fast motion (see fast_motion.py)."""

import asyncio
import gc
import json
import random
import re
import socket
import sys
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from dataclasses import astuple, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from a_home import NOTICES, THINGS, HomeAssistant
from conftest import events
from fast_motion import Web, until
from test_app import Silent
from test_ipad import CODE, unlocked
from test_tts import SPEAKERS, wav
from websockets.asyncio.client import connect

from jarvis import app as apps
from jarvis import config, health, system, team, weather
from jarvis.app import App
from jarvis.core.cloud import GROQ, Provider
from jarvis.core.events import Event, JarvisSaid, Problem, Rings
from jarvis.home.link import Status
from jarvis.memory.meaning import SIZE
from jarvis.pc import presence
from jarvis.places import Place
from jarvis.voice.reference import Reference
from jarvis.voice.sound import Samples

# A Monday
BEGINS = datetime(2027, 1, 4, 5, 0)
_PATIENCE = 600.0
_SMALL_TALK = ("今日は寒いね", "お腹すいたな", "なんか暇だなあ", "やっと仕事が終わったよ", "雨が降ってきた")
_QUESTIONS = (
    "17かける23は？",
    "眠れないときはどうしたらいい",
    "虹が見えるのはどうして",
    "桃太郎を三行で要約して",
)


@dataclass(frozen=True)
class Reading:
    """What JARVIS takes up, late at night."""

    day: int
    tasks: int
    threads: int
    open: int
    # How many things Python keeps, in thousands, and the memory of the process in MiB
    things: int
    memory: int
    # In KiB
    database: int
    logs: int
    copies: int
    spoken: int

    def __str__(self) -> str:
        return "  ".join(f"{value:8}" for value in astuple(self))


class Loudspeaker:
    def __init__(self, device: str, reference: Reference) -> None:
        self._stopped = asyncio.Event()

    async def play(self, samples: Samples) -> None:
        self._stopped.clear()
        with suppress(TimeoutError):
            async with asyncio.timeout(len(samples) / 24000):
                await self._stopped.wait()

    def stop(self) -> None:
        self._stopped.set()

    def turn(self, volume: float) -> None:
        pass

    def close(self) -> None:
        pass


def _said(*pieces: str) -> list[Any]:
    told = [{"message": {"content": piece}, "done": False} for piece in pieces]
    return [0.2, *told, {"message": {"content": ""}, "done": True}]


def _think(request: dict[str, Any]) -> Any:
    """What the models say."""
    if not request["messages"]:
        return {"done": True, "done_reason": "load"}
    asked = str(request["messages"][-1]["content"])
    if request.get("format"):
        facts = re.findall(r"持ち主: (.*だよ)", asked)
        learned = json.dumps({"summary": "雑談をした。", "facts": facts[-1:]}, ensure_ascii=False)
        return [3.0, {"message": {"content": learned}, "done": True}]
    if request["model"] == "small":
        return _said("そう", "ですね。") if any(text in asked for text in _SMALL_TALK) else _said("@")
    return [1.5, *_said("それは、", "次のとおりです。", "391です。", "ほかにもあります。" * 20)]


class Household:
    """The user, the home, the iPad, and everything that JARVIS talks to."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.web = Web()
        self.ha = HomeAssistant(THINGS | NOTICES)
        self.readings: list[Reading] = []
        self.problems: Counter[str] = Counter()
        self.rings: Counter[str] = Counter()
        self.answered = self.spoken = 0
        self.app: App
        self._said = ""
        # Nobody has touched the computer since then.
        self._seen = BEGINS
        self._chance = random.Random(1)
        self._papers = home / "書類"

    def moves_in(self, patch: pytest.MonkeyPatch, *, hurry: bool = False) -> None:
        """Puts everything that is played in its place. In a hurry there is less of what happens all day long."""
        self._hurry, heartbeat = hurry, 600.0 if hurry else 60.0
        # The HTTP client looks for it again with each request, and that takes longer than all the rest.
        patch.setitem(sys.modules, "sniffio", None)
        patch.setattr(apps, "_HEARTBEAT", heartbeat)
        audio = ModuleType("jarvis.voice.audio")
        audio.Loudspeaker = Loudspeaker  # type: ignore[attr-defined]
        patch.setitem(sys.modules, "jarvis.voice.audio", audio)
        patch.setenv("JARVIS_HOME", str(self.home))
        patch.setenv("JARVIS_IPAD_CODE", CODE)
        patch.setenv("HOME_ASSISTANT_TOKEN", HomeAssistant.KEY)
        patch.setattr(apps, "ON_WINDOWS", False)
        patch.setattr(presence, "idle", lambda: (datetime.now() - self._seen).total_seconds())
        patch.setattr(App, "_open_ears", self._no_ears)
        patch.setattr(team, "connect", self._connect)
        patch.setattr(weather, "forecast", self._forecast)
        patch.setattr(system.Gauges, "_look", lambda gauges, takes: system.Load(5.0, 9000, 32000, None))
        # Ollama and VOICEVOX are not started by JARVIS here, so there is no need to look every second.
        patch.setattr("jarvis.server._LOOK", 60.0)
        patch.setattr("jarvis.server._ASK", heartbeat)
        self._papers.mkdir(parents=True)
        for number in range(30):
            (self._papers / f"{number}番目のメモ.txt").write_text(f"{number}番目の大事な話。\n" * 50, "utf-8")
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self._port = free.getsockname()[1]

    async def _no_ears(self, core: Any) -> None:
        return None

    async def _connect(self, at_end: Any, config: Any, *more: Any) -> dict[Provider, httpx.AsyncClient]:
        http = httpx.AsyncClient(base_url=f"{self.web.url}/groq", trust_env=False, timeout=60)
        return {GROQ: await at_end.enter_async_context(http)}

    async def _forecast(self, http: httpx.AsyncClient, place: Place) -> weather.Weather:
        await asyncio.sleep(0.3)
        if self._chance.random() < 0.02:
            raise weather.WeatherError("no answer")
        today, tomorrow = (weather.Day(self._chance.choice((0, 2, 61)), 11.0, 2.0, 40) for _ in range(2))
        return weather.Weather(place.name, 2, round(self._chance.uniform(-2, 14), 1), today, tomorrow)

    def _settings(self) -> config.Config:
        file = self.home / "config.toml"
        papers = json.dumps([str(self._papers)])
        file.write_text(
            f'ollama_url = "{self.web.url}"\n[quick]\nmodel = "small"\n[expert]\nmodel = "big"\n'
            f'[voice]\nurl = "{self.web.url}/voice"\n[home]\nurl = "{self.ha.url}"\nroom = "リビング"\n'
            f'[ipad]\nuse = true\nport = {self._port}\n[weather]\nplace = "東京都 渋谷区"\n'
            f'[pc]\nfolders = {papers}\n[memory]\nmodel = "means"\nfolders = {papers}\n',
            encoding="utf-8",
        )
        return config.load()

    def _serves(self) -> None:
        models = [{"name": name, "size": 10, "size_vram": 10} for name in ("small", "big", "means")]
        page = {"url_citation": {"url": "https://example.com/news", "title": "ニュース"}}
        found = {"choices": [{"delta": {"annotations": [page]}}]}
        self.web.routes |= {
            "GET /api/version": lambda query: {"version": "0.40.26"},
            "GET /api/ps": lambda query: {"models": models},
            "GET /api/tags": lambda query: {"models": models},
            "POST /api/show": lambda request: {},
            "POST /api/chat": _think,
            "POST /api/embed": lambda request: {
                "embeddings": [[self._chance.gauss(0, 1) for _ in range(SIZE)] for _ in request["input"]]
            },
            "GET /voice/version": lambda query: json.dumps("0.26.2").encode(),
            "GET /voice/speakers": lambda query: json.dumps(SPEAKERS).encode(),
            "POST /voice/initialize_speaker": lambda query: {},
            "POST /voice/audio_query": lambda query: {"speedScale": 1.0},
            "POST /voice/synthesis": lambda query: wav(1.0),
            "POST /groq/chat/completions": lambda request: events(found, "今日の主なニュースは三つです。"),
            "GET /groq/models": lambda query: {"data": []},
        }

    # What the user does

    def _happened(self, event: Event) -> None:
        match event:
            case JarvisSaid(text=text):
                self._said += text
                self.spoken += 1
            case Problem(text=text):
                self.problems[text] += 1
            case Rings(tone=tone) if tone:
                self.rings[tone] += 1

    async def peace(self) -> None:
        """Until JARVIS has done everything and is silent."""
        app = self.app
        async with asyncio.timeout(_PATIENCE):
            while app._replies or app._core.tasks.active or not app._mouth.idle:
                await asyncio.sleep(0.2)

    async def says(self, text: str, answer: str = ".") -> None:
        await self.peace()
        self._seen = datetime.now()
        self._said = ""
        self.app.say(text)
        await asyncio.sleep(0.1)
        await self.peace()
        assert re.search(answer, self._said), f"{datetime.now()}: {text} → {self._said}"
        self.answered += 1

    async def stops_the_bell(self, tone: str) -> None:
        """Somebody hears it ring, and has it stop after a while."""
        async with asyncio.timeout(_PATIENCE):
            while not self.app._core.calls.now:
                await asyncio.sleep(1)
        await asyncio.sleep(15)
        assert self.app.quiet()

    async def uses_the_ipad(self, minutes: int) -> None:
        address = f"wss://127.0.0.1:{self._port}/"
        async with connect(address, ssl=unlocked(CODE), proxy=None, max_size=None) as link:
            plan = {
                "title": "会議",
                "begins": f"{datetime.now():%Y-%m-%d} 17:00",
                "ends": f"{datetime.now():%Y-%m-%d} 18:00",
            }
            await link.send(json.dumps({"agenda": [{**plan, "whole_day": False}]}))
            for minute in range(minutes):
                await link.send(json.dumps({"say": self._chance.choice(_SMALL_TALK)}))
                action = "off" if minute % 2 else "on"
                await link.send(json.dumps({"home": {"id": "light.bed", "action": action}}))
                with suppress(TimeoutError):
                    async with asyncio.timeout(60):
                        async for _news in link:
                            pass

    async def _day(self, number: int, day: datetime) -> None:
        def at(hour: int, minute: int = 0) -> Any:
            return until(day.replace(hour=hour, minute=minute))

        await at(7)
        await self.stops_the_bell("alarm")
        await self.says("おはよう", "おはよう")
        await self.says("今日の天気は？", "度")
        await self.says("電気をつけて", "つけ")
        await self.says("パスタのタイマーを8分で", "8分")
        await self.stops_the_bell("timer")
        await self.ha.change("binary_sensor.door", "on")
        await self.ha.change("binary_sensor.door", "off")
        await self.ha.change("person.taro", "not_home")
        await at(12, 30)
        for question in _QUESTIONS:
            await self.says(f"{question}（{number}回目）", "391")
        (self._papers / f"{number % 30}番目のメモ.txt").write_text(
            f"{number}日目に書き直した。\n" * 40, "utf-8"
        )
        await at(15)
        await self.uses_the_ipad(2 if self._hurry else 10)
        await at(18)
        await self.ha.change("person.taro", "home")
        await self.says("ただいま", "おかえり|お帰り")
        await self.says("今日の主なニュースを調べて", "三つ")
        await self.says("エアコンを26度にして", "26度")
        for _ in range(4 if self._hurry else 20):
            await self.says(self._chance.choice(_SMALL_TALK), "そうですね")
            await asyncio.sleep(self._chance.uniform(5, 200))
        await self.says(f"{number}日目の晩ご飯はカレーって覚えて", "覚え")
        await self.says(f"うちの{number}番目の猫は白だよ")
        if number > 2:
            await self.says(f"{number - 2}日目の晩ご飯のことは忘れて", "忘れ")
        await self.says("元に戻して", "戻し|取り消し")
        await self.says("30分後に玄関の鍵を確認するように教えて", "30分後")
        await at(22, 30)
        await self.says("おやすみ", "おやすみ")
        await at(23, 59)
        await asyncio.sleep(3 * 3600)
        await self._trouble()
        await at_night(day)
        self.readings.append(await self._measure(number))

    async def _trouble(self) -> None:
        """Now and then something is not there for a while."""
        self.web.down = True
        await self.ha.hang_up()
        await asyncio.sleep(690)
        self.web.down = False
        await self.ha.hang_up()

    async def _sensors(self) -> None:
        """At home there is always something that changes."""
        while True:
            await asyncio.sleep(60)
            await self.ha.change("sensor.power", str(self._chance.randrange(200, 2000)))
            await self.ha.change("sensor.living_temperature", f"{self._chance.uniform(15, 25):.1f}")

    async def _measure(self, number: int) -> Reading:
        gc.collect()
        data = self.home / "data"
        own = await asyncio.to_thread(health.Diary(lambda: [])._look, [], len(asyncio.all_tasks()))
        return Reading(
            *(number, own.tasks, own.threads, own.open, sys.getallocatedblocks() // 1000, own.jarvis),
            sum(file.stat().st_size for file in data.glob("jarvis.db*")) // 1024,
            sum(file.stat().st_size for file in (data / "logs").glob("*")) // 1024,
            *(len(list((data / "backup").glob("*.zip"))), self.spoken),
        )

    async def live(self, count: int, told: Callable[[Reading], None] = lambda reading: None) -> None:
        """Lives through so many days."""
        self._serves()
        async with self.web.running(), self.ha.running():
            self.app = App(self._settings(), voice=True, screen=Silent)
            self.app._bus.subscribe(self._happened)
            running = asyncio.create_task(self.app.run())
            async with asyncio.timeout(_PATIENCE):
                while not (self.app._home and self.app._home.link.status is Status.ONLINE):
                    await asyncio.sleep(0.1)
            sensors = asyncio.create_task(self._sensors())
            await self.says("毎朝7時に起こして", "7時")
            await self.says("玄関のドアが開いたら教えて", "ドア")
            for number in range(1, count + 1):
                await self._day(number, BEGINS + timedelta(days=number - 1))
                told(self.readings[-1])
                assert not running.done(), running.exception()
            for job in (sensors, running):
                job.cancel()
            await asyncio.gather(sensors, running, return_exceptions=True)


async def at_night(day: datetime) -> None:
    await until((day + timedelta(days=1)).replace(hour=4, minute=30))
