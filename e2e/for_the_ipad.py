"""JARVIS with stand-ins for the AI models: what the tests of the iPad app talk to.

uv run python e2e/for_the_ipad.py

The app finds it at port 11437 of this computer. The tests say at port 11439 what else happens on the PC.
"""

import asyncio
import json
import math
import os
import sys
import tempfile
import time
from collections.abc import AsyncGenerator
from contextlib import suppress
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).parents[1] / "tests"))

from a_home import HomeAssistant
from conftest import Cloud, StubServer, events

from jarvis import config, system, team, weather
from jarvis.app import App
from jarvis.config import HomeConfig, IpadConfig, WeatherConfig
from jarvis.core.cloud import GROQ
from jarvis.core.events import EventBus, MicrophoneTurned, Talking
from jarvis.places import Place
from jarvis.voice.sound import Samples
from jarvis.voice.stt import Transcript

CODE = "ABCDEFGHJKMNPQRSTVWXYZ012"
OTHER_CODE = "0123456789ABCDEFGHJKMNPQR"
_CONTROL = 11439

_CODE = """`csv` を使うと、1 行ずつ読み込めます。
```python
import csv

with open("data.csv", encoding="utf-8") as file:
    for row in csv.DictReader(file):
        print(row["名前"], row["金額"])
```
1 行目を見出しとして使います。"""
_ANSWERS = {
    "コード": _CODE,
    "17": "391です。",
}


def chat(request: dict[str, Any]) -> Any:
    if not request["messages"]:
        return {"done": True, "done_reason": "load"}
    asked = request["messages"][-1]["content"]
    if "空は" in asked:
        return 500, {"error": "the stand-in does not know"}
    answer = "@" if request["model"] == "small" else next((a for q, a in _ANSWERS.items() if q in asked), "@")
    # Long enough to see how JARVIS thinks.
    pause = 0 if request["model"] == "small" else 1.5
    return [
        pause,
        {"message": {"content": answer}, "done": False},
        {"message": {"content": ""}, "done": True},
    ]


def outside(request: dict[str, Any]) -> list[Any]:
    """What the AI service on the internet knows."""
    if "天気" not in request["messages"][-1]["content"]:
        return events("太陽の光のうち、青い光がいちばん散らばりやすいからです。")
    page = {"url_citation": {"url": "https://example.com/osaka", "title": "大阪の天気"}}
    pages = {"choices": [{"delta": {"annotations": [page]}}]}
    return events(pages, "今日の大阪は晴れで、最高気温は 12 度の予想です。")


class Screen:
    help = ""
    interactive = True

    def __init__(self, bus: EventBus) -> None:
        pass

    def note(self, text: str, *, passing: bool = False) -> None:
        print(text, flush=True)

    async def lines(self) -> AsyncGenerator[str]:
        await asyncio.Event().wait()
        yield ""


class Reader:
    """Hears always the same, if there is anything to hear."""

    def transcribe(self, sound: Samples) -> Transcript:
        print(f"heard {len(sound) / 16000:.1f} s", flush=True)
        return Transcript("おはよう" if len(sound) > 1600 else "")


class Gauges:
    def read(self) -> system.Load:
        busy = 0.5 + 0.5 * math.sin(time.monotonic() / 5)
        gpu = system.GpuLoad("NVIDIA GeForce RTX 3060", round(20 + 60 * busy), 8650, 12288, 61)
        return system.Load(round(8 + 20 * busy, 1), 14_900, 32_600, gpu)


async def forecast(http: httpx.AsyncClient, place: Place) -> weather.Weather:
    return weather.Weather(place.name, 2, 8.4, weather.Day(2, 11.2, 3.1, 10), weather.Day(61, 9.0, 4.2, 80))


def levels() -> tuple[float, float]:
    """Somebody who talks, with pauses."""
    now = time.monotonic()
    loud = (
        max(0.0, math.sin(2.1 * now)) * (0.55 + 0.45 * math.sin(23 * now)) * (0.7 + 0.3 * math.sin(7.3 * now))
    )
    return -58 + 40 * loud, -42 + 30 * loud


async def serve(app: App, settings: config.Config) -> None:
    """Does what the tests ask for, one after the other."""
    loop = asyncio.get_running_loop()
    port = settings.ipad.port
    plans: set[asyncio.Task[str]] = set()

    def do(what: str, how: Any) -> None:
        match what:
            case "door":
                app.let_ipad_in(IpadConfig(bool(how), port))
            case "code":
                os.environ["JARVIS_IPAD_CODE"] = how or CODE
                app.let_ipad_in(IpadConfig(True, port))
            case "microphone":
                app._bus.publish(MicrophoneTurned(how))
            case "talking":
                app._bus.publish(Talking(how))
            case "say":
                app.say(how)
            case "later" if how:
                plans.add(loop.create_task(app.plan_later(how)))
            case "later":
                for rule in app.rules:
                    app._routines.rules.drop(rule.id)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            wish = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            for what, how in wish.items():
                loop.call_soon_threadsafe(do, what, how)
            self.send_response(204)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", _CONTROL), Handler)
    await asyncio.to_thread(server.serve_forever)


async def main() -> None:
    home = Path(tempfile.mkdtemp())
    os.environ["JARVIS_HOME"] = str(home)
    os.environ["JARVIS_IPAD_CODE"] = CODE
    os.environ["HOME_ASSISTANT_TOKEN"] = HomeAssistant.KEY
    stub = StubServer()
    stub.routes |= {
        "GET /api/version": lambda query: {"version": "0.40.26"},
        "GET /api/ps": lambda query: {"models": []},
        "GET /api/tags": lambda query: {"models": []},
        "POST /api/chat": chat,
        "POST /api/show": lambda request: {},
    }
    cloud = Cloud(stub)
    cloud.has_key(GROQ)
    stub.routes["GET /groq/models"] = lambda query: {"data": []}
    stub.routes["POST /groq/chat/completions"] = outside

    async def connect(at_end: object, settings: object) -> object:
        return cloud.services

    team.connect = connect  # type: ignore[assignment]
    weather.forecast = forecast
    system.Gauges = Gauges  # type: ignore[assignment,misc]
    system.gpu = lambda: None
    settings = config.load()
    settings = replace(
        settings,
        ollama_url=stub.url,
        quick=replace(settings.quick, model="small"),
        voice=replace(settings.voice, url="http://127.0.0.1:9"),
        ipad=IpadConfig(True, settings.ipad.port),
        weather=WeatherConfig("東京都 千代田区"),
    )
    app = App(settings, voice=False, screen=Screen)
    app.levels = levels  # type: ignore[method-assign]
    app._stt = Reader()
    async with HomeAssistant().running() as house, asyncio.TaskGroup() as group:
        app._config = replace(settings, home=HomeConfig(house.url, "リビング"))
        group.create_task(app.run())
        group.create_task(serve(app, settings))


if __name__ == "__main__":
    with suppress(KeyboardInterrupt):
        asyncio.run(main())
