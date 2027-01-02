"""A home to test with, told the way Home Assistant tells about one."""

import asyncio
import contextlib
import json
import threading
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit

import httpx
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from jarvis.home.things import House, build

AREAS = [
    {"area_id": "living", "name": "リビング", "aliases": []},
    {"area_id": "bed", "name": "寝室", "aliases": []},
    {"area_id": "kitchen", "name": "キッチン", "aliases": []},
    {"area_id": "entrance", "name": "玄関", "aliases": []},
    {"area_id": "study", "name": "Office", "aliases": []},
]
_WHITE = {
    "supported_color_modes": ["color_temp"],
    "min_color_temp_kelvin": 2700,
    "max_color_temp_kelvin": 6500,
}
_COOLER = {
    "hvac_modes": ["off", "cool", "heat", "dry", "fan_only", "auto"],
    "min_temp": 16,
    "max_temp": 30,
    "target_temp_step": 0.5,
    "supported_features": 1 | 8 | 128 | 256,
}
# Id: room, name, state, and what else there is to it
THINGS: dict[str, tuple[str | None, str, str, dict[str, Any]]] = {
    "light.ceiling": (
        "living",
        "シーリングライト",
        "on",
        {**_WHITE, "brightness": 153, "color_mode": "color_temp"},
    ),
    "light.stand": ("living", "スタンドライト", "off", {"supported_color_modes": ["hs", "color_temp"]}),
    "light.bed": ("bed", "シーリングライト", "off", _WHITE),
    "light.kitchen": ("kitchen", "キッチンの照明", "on", {"supported_color_modes": ["onoff"]}),
    "light.entrance": ("entrance", "玄関ライト", "off", {"supported_color_modes": ["brightness"]}),
    "climate.living": (
        "living",
        "エアコン",
        "heat",
        {**_COOLER, "temperature": 22, "current_temperature": 20.5},
    ),
    "climate.bed": ("bed", "エアコン", "off", {**_COOLER, "current_temperature": 18}),
    "cover.living": (
        "living",
        "カーテン",
        "open",
        {"device_class": "curtain", "current_position": 100, "supported_features": 15},
    ),
    "cover.bed": ("bed", "ブラインド", "closed", {"device_class": "blind", "supported_features": 11}),
    "cover.garage": (None, "ガレージ", "closed", {"device_class": "garage", "supported_features": 11}),
    "lock.entrance": ("entrance", "スマートロック", "locked", {"supported_features": 0}),
    "binary_sensor.door": ("entrance", "玄関ドア", "off", {"device_class": "door"}),
    "binary_sensor.window": ("bed", "窓", "on", {"device_class": "window"}),
    "binary_sensor.kitchen_window": ("kitchen", "小窓", "off", {"device_class": "window"}),
    "media_player.tv": (
        "living",
        "テレビ",
        "on",
        {
            "device_class": "tv",
            "volume_level": 0.2,
            "source_list": ["YouTube", "HDMI 1"],
            "supported_features": 4 | 8 | 128 | 256 | 1 | 2048 | 16384,
        },
    ),
    "media_player.speaker": (
        "bed",
        "スピーカー",
        "paused",
        {"volume_level": 0.3, "supported_features": 4 | 8 | 16 | 32 | 1 | 16384},
    ),
    "fan.living": ("living", "サーキュレーター", "off", {"percentage": 0, "supported_features": 1 | 16 | 32}),
    "switch.vent": ("kitchen", "換気扇", "off", {}),
    "switch.humidifier": ("bed", "加湿器", "off", {}),
    "switch.kettle": ("kitchen", "電気ケトル", "off", {"device_class": "outlet"}),
    "switch.tree": ("living", "クリスマスツリー", "off", {"device_class": "outlet"}),
    "vacuum.cleaner": ("living", "ロボット掃除機", "docked", {"supported_features": 8192 | 16 | 8 | 4}),
    "sensor.living_temperature": (
        "living",
        "温湿度計 温度",
        "21.4",
        {"device_class": "temperature", "unit_of_measurement": "°C"},
    ),
    "sensor.living_humidity": (
        "living",
        "温湿度計 湿度",
        "38",
        {"device_class": "humidity", "unit_of_measurement": "%"},
    ),
    "sensor.power": (None, "家全体の消費電力", "412", {"device_class": "power", "unit_of_measurement": "W"}),
    "scene.movie": (None, "映画モード", "unknown", {"entity_id": ["light.ceiling", "light.stand"]}),
    "scene.good_night": (None, "おやすみ", "unknown", {"entity_id": ["light.ceiling"]}),
    "script.bed_time": (None, "寝る準備", "off", {"mode": "single"}),
}


# People, and what notices something. Not every home has these.
NOTICES: dict[str, tuple[str | None, str, str, dict[str, Any]]] = {
    "person.taro": (None, "太郎", "not_home", {}),
    "person.hanako": (None, "花子", "not_home", {}),
    "binary_sensor.motion": ("entrance", "人感センサー", "off", {"device_class": "motion"}),
    "binary_sensor.desk": ("study", "デスク 人感", "on", {"device_class": "motion"}),
    "binary_sensor.leak": ("kitchen", "水漏れセンサー", "off", {"device_class": "moisture"}),
    "sensor.washer": (
        None,
        "洗濯機 消費電力",
        "320",
        {"device_class": "power", "unit_of_measurement": "W"},
    ),
}


def told(things: Mapping[str, Any] = THINGS, /, **states: str) -> dict[str, dict[str, Any]]:
    """What Home Assistant tells about the states; `states`: what is different, with `__` for the dot."""
    said = {
        id: {"entity_id": id, "state": state, "attributes": {"friendly_name": name, **about}}
        for id, (_, name, state, about) in things.items()
    }
    for id, state in states.items():
        said[id.replace("__", ".")]["state"] = state
    return said


def entities(things: Mapping[str, Any] = THINGS, /) -> list[dict[str, Any]]:
    return [
        {"entity_id": id, "area_id": area, "device_id": None, "aliases": [], "name": None}
        for id, (area, *_) in things.items()
    ]


def home(things: Mapping[str, Any] = THINGS, /, **states: str) -> House:
    return build(AREAS, [], entities(things), told(things, **states), things)


class HomeAssistant:
    """Home Assistant itself, as far as JARVIS needs it: it does as it is told, and tells what has changed."""

    KEY = "the-key"

    def __init__(self, things: Mapping[str, Any] = THINGS) -> None:
        self.states = told(things)
        self.entities = entities(things)
        self.areas = [dict(area) for area in AREAS]
        self.open = set(things)
        # All that it was told to do: service, things, data
        self.calls: list[tuple[str, tuple[str, ...], dict[str, Any]]] = []
        # What does not react, and what fails with which message.
        self.stuck: set[str] = set()
        self.broken: dict[str, str] = {}
        # Whoever only uses the home may not see everything.
        self.is_admin = True
        # Somebody has an account there.
        self.is_set_up = True
        # The names of the keys that were handed out, and the first keys that were given back.
        self.keys: list[str] = []
        self.given_back: list[str] = []
        self.url = ""
        self._lines: set[ServerConnection] = set()
        self._contexts = 0

    @asynccontextmanager
    async def running(self, port: int = 0) -> AsyncIterator["HomeAssistant"]:
        async with serve(self._talk, "127.0.0.1", port) as server:
            self.url = f"http://127.0.0.1:{next(iter(server.sockets)).getsockname()[1]}"
            yield self

    @asynccontextmanager
    async def with_pages(self) -> AsyncIterator["HomeAssistant"]:
        """The same with its pages, on which the user signs in."""
        async with self.running():
            inside = urlsplit(self.url).port

            async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
                with contextlib.suppress(OSError, asyncio.IncompleteReadError):
                    head = await reader.readuntil(b"\r\n\r\n")
                    if b" /api/websocket" in head.split(b"\r\n")[0]:
                        there, back = await asyncio.open_connection("127.0.0.1", inside)
                        back.write(head)
                        await asyncio.gather(_pass_on(reader, back), _pass_on(there, writer))
                    else:
                        await self._serve_page(head.decode(), reader, writer)
                writer.close()

            async with await asyncio.start_server(answer, "127.0.0.1", 0) as front:
                self.url = f"http://127.0.0.1:{front.sockets[0].getsockname()[1]}"
                yield self
                # Whoever is still connected would keep it open.
                front.close_clients()

    @contextmanager
    def beside(self) -> Iterator["HomeAssistant"]:
        """Runs it in a thread of its own, for a test that has no time for it."""
        ready, over = threading.Event(), asyncio.Event()
        loop = asyncio.new_event_loop()

        async def run() -> None:
            async with self.with_pages():
                ready.set()
                await over.wait()

        thread = threading.Thread(target=lambda: loop.run_until_complete(run()), daemon=True)
        thread.start()
        assert ready.wait(5)
        yield self
        loop.call_soon_threadsafe(over.set)
        thread.join(5)

    async def _serve_page(
        self, head: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        method, path, _ = head.splitlines()[0].split()
        length = next(
            (int(line[15:]) for line in head.splitlines() if line.lower().startswith("content-length:")), 0
        )
        sent = {name: values[0] for name, values in parse_qs((await reader.read(length)).decode()).items()}
        status, told = 404, cast(Any, None)
        match method, path:
            case "GET", "/manifest.json":
                status, told = 200, {"name": "Home Assistant"}
            case "GET", "/api/onboarding" if not self.is_set_up:
                status, told = 200, [{"step": "user", "done": False}]
            case "POST", "/auth/token" if sent.get("action") == "revoke":
                self.given_back.append(sent["token"])
                status = 200
            case "POST", "/auth/token" if sent.get("code") == "the-code":
                status, told = 200, {"access_token": self.KEY, "refresh_token": "the-first-key"}
            case "POST", "/auth/token":
                status = 400
        body = json.dumps(told).encode()
        writer.write(
            f"HTTP/1.1 {status} -\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body
        )
        await writer.drain()

    async def hang_up(self) -> None:
        for line in tuple(self._lines):
            await line.close()

    async def change(self, id: str, state: str, because: str = "", **about: Any) -> None:
        """Something changes at home."""
        before = self.states.get(id)
        name = {"friendly_name": THINGS[id][1]} if id in THINGS else {}
        self.states[id] = {
            "entity_id": id,
            "state": state,
            "attributes": {**(before["attributes"] if before else name), **about},
            "context": {"id": because or "somebody", "parent_id": None},
        }
        await self.tell("state_changed", entity_id=id, old_state=before, new_state=self.states[id])

    async def tell(self, event: str, **data: Any) -> None:
        for line in tuple(self._lines):
            told = {"id": 1, "type": "event", "event": {"event_type": event, "data": data}}
            await line.send(json.dumps(told))

    async def _talk(self, line: ServerConnection) -> None:
        await line.send(json.dumps({"type": "auth_required", "ha_version": "2026.12.4"}))
        if json.loads(await line.recv()).get("access_token") != self.KEY:
            await line.send(json.dumps({"type": "auth_invalid", "message": "Invalid access token"}))
            return
        await line.send(json.dumps({"type": "auth_ok", "ha_version": "2026.12.4"}))
        self._lines.add(line)
        try:
            while True:
                asked = json.loads(await line.recv())
                try:
                    said = {"success": True, "result": await self._do(asked)}
                except PermissionError as error:
                    said = {"success": False, "error": {"code": "unauthorized", "message": str(error)}}
                except ValueError as error:
                    said = {"success": False, "error": {"code": "invalid", "message": str(error)}}
                await line.send(json.dumps({"id": asked["id"], "type": "result", **said}))
        except ConnectionClosed:
            pass
        finally:
            self._lines.discard(line)

    async def _do(self, asked: dict[str, Any]) -> Any:
        match asked["type"]:
            case "get_config":
                return {"location_name": "うち"}
            case "auth/long_lived_access_token":
                if asked["client_name"] in self.keys:
                    raise ValueError(f"{asked['client_name']} already exists")
                self.keys.append(asked["client_name"])
                return self.KEY
            case "get_states":
                return list(self.states.values())
            case "config/area_registry/list":
                return self.areas
            case "config/device_registry/list":
                return []
            case "config/entity_registry/list":
                return [
                    {**e, "options": {"conversation": {"should_expose": e["entity_id"] in self.open}}}
                    for e in self.entities
                ]
            case "config/entity_registry/get_entries":
                return {e["entity_id"]: e for e in self.entities if e["entity_id"] in asked["entity_ids"]}
            case "homeassistant/expose_entity/list":
                if not self.is_admin:
                    raise PermissionError("Unauthorized")
                return {"exposed_entities": {id: {"conversation": True} for id in self.open}}
            case "homeassistant/expose_entity":
                change = self.open.update if asked["should_expose"] else self.open.difference_update
                change(asked["entity_ids"])
                return None
            case "call_service":
                return await self._serve(asked)
            case _:
                return None

    async def _serve(self, asked: dict[str, Any]) -> dict[str, Any]:
        self._contexts += 1
        because = f"context-{self._contexts}"
        service, data = f"{asked['domain']}.{asked['service']}", asked["service_data"]
        things = tuple(asked.get("target", {}).get("entity_id", ()))
        self.calls.append((service, things, data))
        for id in things:
            if id in self.broken:
                raise ValueError(self.broken[id])
        if service == "scene.apply":
            for id, state in data["entities"].items():
                about = {what: value for what, value in state.items() if what != "state"}
                await self.change(id, state["state"], because, **about)
        for id in things:
            if id not in self.stuck:
                await self._serve_one(service, id, data, because)
        return {"context": {"id": because, "parent_id": None}}

    async def _serve_one(self, service: str, id: str, data: dict[str, Any], because: str) -> None:
        match service.partition(".")[2]:
            case "turn_on" if id.startswith("scene."):
                for light in THINGS[id][3]["entity_id"]:
                    await self.change(light, "off", because)
            case "turn_on" if id.startswith("script."):
                await self.change("light.kitchen", "off", because)
            case "turn_on":
                about = {}
                if (percent := data.get("brightness_pct")) is not None:
                    about["brightness"] = round(percent * 2.55)
                await self.change(id, "on", because, **about)
            case "turn_off":
                await self.change(id, "off", because)
            case "set_hvac_mode":
                await self.change(id, data["hvac_mode"], because)
            case "set_temperature":
                await self.change(id, self.states[id]["state"], because, **data)
            case "open_cover":
                await self.change(id, "opening", because)
            case "close_cover":
                await self.change(id, "closing", because)
            case "lock" | "unlock" as turned:
                await self.change(id, f"{turned}ing", because)
                await asyncio.sleep(0.02)
                await self.change(id, f"{turned}ed", because)
            case "volume_set":
                await self.change(id, self.states[id]["state"], because, **data)
            case "start":
                await self.change(id, "cleaning", because)
            case "return_to_base":
                await self.change(id, "returning", because)
            case _:
                pass


async def _pass_on(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(OSError):
        while some := await reader.read(65536):
            writer.write(some)
            await writer.drain()
    writer.close()


def come_back(page: str, **said: str) -> httpx.Response:
    """What the browser does once the user has signed in on that page: it goes back to JARVIS."""
    asked = {name: values[0] for name, values in parse_qs(urlsplit(page).query).items()}
    brings = {"code": "the-code", "state": asked["state"], **said}
    return httpx.get(asked["redirect_uri"], params=brings, trust_env=False)
