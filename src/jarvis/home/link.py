"""The line to Home Assistant, which knows all the lamps, locks and sensors and how to talk to them.

It is kept open for as long as JARVIS runs, so everything that changes at home is
known at once. Nothing but the things that the user has opened to assistants in
Home Assistant is taken notice of.
"""

import asyncio
import itertools
import json
import logging
import ssl
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from enum import StrEnum
from typing import Any

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import WebSocketException

from .deeds import HomeError
from .things import House, build

log = logging.getLogger(__name__)

_FIRST_WAIT, _LONGEST_WAIT = 1.0, 30.0
_LIMIT = 10.0
# Some things are reached over the internet, and take their time.
_DEED_LIMIT = 20.0
# All the states of a big home at once
_MOST_BYTES = 64 * 2**20
# Home Assistant does not say when something is opened to assistants, or closed.
_LOOK_AGAIN = 300.0
# After one change in what there is, more follow.
_SETTLES = 1.0
_REMEMBERED_CHANGES = 2000

_REGISTRIES = ("area_registry_updated", "device_registry_updated", "entity_registry_updated")
# What JARVIS makes for itself is none of the things at home.
_OWN = "scene.jarvis_"


class Status(StrEnum):
    OFF = "off"
    CONNECTING = "connecting"
    ONLINE = "online"
    # The key is not good, or not any more.
    REFUSED = "refused"
    UNREACHABLE = "unreachable"


class Refused(HomeError):
    """Home Assistant does not take the key."""


class Unreachable(HomeError):
    """There is no line just now."""


class Link:
    """One Home Assistant, and the home as it is just now."""

    def __init__(self, url: str, token: str, changed: Callable[[], None] = lambda: None) -> None:
        self.url = url.rstrip("/")
        self.status = Status.CONNECTING
        self.house = House()
        # What the home is called there
        self.name = ""
        self._token = token
        self._changed = changed
        self._line: ClientConnection | None = None
        self._numbers = itertools.count(1)
        self._asked: dict[int, asyncio.Future[Any]] = {}
        self._states: dict[str, dict[str, Any]] = {}
        self._told: tuple[Any, ...] = ()
        # What told the kind and the name of each thing when the home was put together.
        self._built_from: dict[str, tuple[Any, ...]] = {}
        self._stale = asyncio.Event()
        self._news = asyncio.Event()
        # What has changed, and because of what.
        self._changes: deque[tuple[str, frozenset[str]]] = deque(maxlen=_REMEMBERED_CHANGES)

    async def run(self) -> None:
        """Keeps the line open until this is cancelled, or the key turns out to be no good."""
        wait = _FIRST_WAIT
        while True:
            try:
                async with open_line(self.url, self._token) as line:
                    wait = _FIRST_WAIT
                    await self._stay(line)
            except Refused:
                # Home Assistant shuts out whoever keeps trying with a wrong key.
                log.warning("Home Assistant refuses the key")
                self._be(Status.REFUSED)
                return
            except (OSError, WebSocketException, TimeoutError, HomeError) as why:
                log.info("no line to Home Assistant: %s: %s", type(why).__name__, why)
            self._be(Status.UNREACHABLE)
            await asyncio.sleep(wait)
            wait = min(wait * 2, _LONGEST_WAIT)

    # What is to be done

    async def call(self, service: str, data: Mapping[str, Any], things: Sequence[str] = ()) -> str:
        """Has something done, and waits until it is. Returns what the changes can be known by."""
        domain, _, name = service.partition(".")
        log.info("home: %s %s %s", service, " ".join(things), dict(data) if service != "scene.apply" else "")
        target = {"target": {"entity_id": list(things)}} if things else {}
        answer = await self.ask(
            "call_service", _DEED_LIMIT, domain=domain, service=name, service_data=dict(data), **target
        )
        return str((answer or {}).get("context", {}).get("id", ""))

    async def until(self, so: Callable[[], bool], limit: float) -> bool:
        """Waits until that is so; False if it takes longer than the limit."""
        try:
            async with asyncio.timeout(limit):
                while not so():
                    await self._news.wait()
        except TimeoutError:
            return False
        return True

    def changed_by(self, mark: str) -> set[str]:
        """What has changed because of something that was done."""
        return {id for id, because in self._changes if mark and mark in because}

    async def ask(self, kind: str, limit: float = _LIMIT, **more: Any) -> Any:
        """One command, and what comes back. Raises HomeError with what Home Assistant says."""
        if self._line is None:
            raise Unreachable("no line")
        number = next(self._numbers)
        answer = self._asked[number] = asyncio.get_running_loop().create_future()
        try:
            async with asyncio.timeout(limit):
                await self._line.send(json.dumps({"id": number, "type": kind, **more}))
                return await answer
        except TimeoutError as error:
            raise HomeError(f"no answer to {kind}") from error
        except WebSocketException as error:
            raise Unreachable(str(error)) from error
        finally:
            del self._asked[number]

    async def open_up(self, things: Iterable[str], now: bool) -> None:
        """Opens things to assistants, or closes them. That is kept in Home Assistant."""
        await self.ask(
            "homeassistant/expose_entity",
            assistants=["conversation"],
            entity_ids=list(things),
            should_expose=now,
        )
        self._stale.set()

    def look_again(self) -> None:
        """Somebody else has opened something to assistants. Home Assistant does not say so by itself."""
        self._stale.set()

    async def everything(self) -> list[dict[str, Any]]:
        """All that Home Assistant has and JARVIS could use, for the user to choose from."""
        allowed = await self._allowed({})
        areas, devices, entities = await self._registries()
        states = {id: state for id, state in self._states.items() if not id.startswith(_OWN)}
        house = build(areas, devices, entities, states, states)
        return [
            {
                "id": thing.id,
                "name": thing.name,
                "kind": thing.kind.value,
                "room": thing.place.name if thing.place else "",
                "open": thing.id in allowed,
            }
            for thing in house.things.values()
        ]

    # The line

    async def _stay(self, line: ClientConnection) -> None:
        self._line = line
        reading = asyncio.create_task(self._read(line))
        watching: asyncio.Task[None] | None = None
        try:
            await asyncio.gather(
                *(self.ask("subscribe_events", event_type=event) for event in ("state_changed", *_REGISTRIES))
            )
            self.name = str((await self.ask("get_config")).get("location_name", ""))
            await self._get_to_know()
            self._be(Status.ONLINE)
            watching = asyncio.create_task(self._keep_up())
            await reading
        finally:
            self._line = None
            for task in (reading, watching):
                if task:
                    task.cancel()
                    with suppress(asyncio.CancelledError, OSError, WebSocketException):
                        await task

    async def _read(self, line: ClientConnection) -> None:
        try:
            async for message in line:
                told = json.loads(message)
                if told.get("type") == "event":
                    self._take(told["event"])
                elif answer := self._asked.get(told.get("id")):
                    if answer.done():
                        continue
                    if told.get("success"):
                        answer.set_result(told.get("result"))
                    else:
                        answer.set_exception(HomeError(told.get("error", {}).get("message", "?")))
        finally:
            for answer in self._asked.values():
                if not answer.done():
                    answer.set_exception(Unreachable("the line is gone"))

    def _take(self, event: dict[str, Any]) -> None:
        """Something has happened at home."""
        if event["event_type"] != "state_changed":
            self._stale.set()
            return
        id, new = event["data"]["entity_id"], event["data"]["new_state"]
        if id.startswith(_OWN):
            return
        thing = self.house.things.get(id)
        if new is None:
            self._states.pop(id, None)
            if thing:
                self._stale.set()
            return
        before, self._states[id] = self._states.get(id), new
        if before is None:
            self._stale.set()
        if thing is None:
            return
        thing.state, thing.about = str(new.get("state", "")), new.get("attributes", {})
        if thing.is_known and _telling(thing.about) != self._built_from.get(id):
            self._stale.set()
        because = new.get("context") or {}
        marks = (because.get("id"), because.get("parent_id"))
        self._changes.append((id, frozenset(mark for mark in marks if mark)))
        news, self._news = self._news, asyncio.Event()
        news.set()
        self._changed()

    async def _keep_up(self) -> None:
        """Gets to know the home again when something was added, renamed or moved."""
        while True:
            with suppress(TimeoutError):
                async with asyncio.timeout(_LOOK_AGAIN):
                    await self._stale.wait()
                await asyncio.sleep(_SETTLES)
            self._stale.clear()
            try:
                await self._get_to_know()
            except HomeError as why:
                log.info("the home was not looked at again: %s", why)

    async def _get_to_know(self) -> None:
        areas, devices, entities = await self._registries()
        # Last, so that it is not older than what comes as news.
        states = {state["entity_id"]: state for state in await self.ask("get_states")}
        self._states = {id: state for id, state in states.items() if not id.startswith(_OWN)}
        allowed = await self._allowed({entity["entity_id"]: entity for entity in entities})
        aliases = await self._aliases([id for id in allowed if id in {e["entity_id"] for e in entities}])
        entities = [{**entity, "aliases": aliases.get(entity["entity_id"], ())} for entity in entities]
        built_from = {
            id: _telling(self._states[id].get("attributes", {}))
            for id in sorted(allowed & self._states.keys())
        }
        where = [
            [device.get(what) for what in ("id", "area_id", "name", "name_by_user")] for device in devices
        ]
        told = (areas, where, entities, built_from)
        if told == self._told:
            for id, thing in self.house.things.items():
                state = self._states[id]
                thing.state, thing.about = str(state.get("state", "")), state.get("attributes", {})
        else:
            self._told, self._built_from = told, built_from
            self.house = build(areas, devices, entities, self._states, allowed)
            log.info(
                "home: %d things in %d rooms", len(self.house.things), len({*_rooms(self.house)} - {None})
            )
        self._changed()

    async def _registries(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        areas, devices, entities = await asyncio.gather(
            *(self.ask(f"config/{kind}_registry/list") for kind in ("area", "device", "entity"))
        )
        return areas, devices, entities

    async def _allowed(self, entities: Mapping[str, Mapping[str, Any]]) -> set[str]:
        """What the user has opened to assistants."""
        try:
            told = await self.ask("homeassistant/expose_entity/list")
        except Unreachable:
            raise
        except HomeError:
            # Whoever does not look after the home may not see that list.
            return {
                id
                for id, entity in entities.items()
                if entity.get("options", {}).get("conversation", {}).get("should_expose")
            }
        exposed = told.get("exposed_entities", {})
        return {id for id, to in exposed.items() if to.get("conversation") and not id.startswith(_OWN)}

    async def _aliases(self, ids: list[str]) -> dict[str, list[str]]:
        """What else the user calls the things."""
        try:
            entries = await self.ask("config/entity_registry/get_entries", entity_ids=ids)
        except Unreachable:
            raise
        except HomeError:
            return {}
        return {
            id: [alias for alias in entry.get("aliases") or () if alias]
            for id, entry in entries.items()
            if entry
        }

    def _be(self, status: Status) -> None:
        if status is not self.status:
            self.status = status
            self._changed()


@asynccontextmanager
async def visit(url: str, token: str, patience: float = 20.0) -> AsyncIterator[Link]:
    """The home for a moment, for whoever only wants to look at something or to change it."""
    news = asyncio.Event()
    link = Link(url, token, news.set)
    running = asyncio.create_task(link.run())
    try:
        with suppress(TimeoutError):
            async with asyncio.timeout(patience):
                while link.status is Status.CONNECTING:
                    await news.wait()
                    news.clear()
        if link.status is Status.REFUSED:
            raise Refused("このキーは、もう使えません。もう一度つないでください。")
        if link.status is not Status.ONLINE:
            raise Unreachable("Home Assistant が動いているか確認してください。")
        yield link
    finally:
        running.cancel()
        with suppress(asyncio.CancelledError):
            await running


def _telling(about: Mapping[str, Any]) -> tuple[Any, ...]:
    """If one of these changes, a thing goes by another name or is another kind of thing."""
    return tuple(about.get(what) for what in ("friendly_name", "device_class", "source_list"))


def _rooms(house: House) -> Iterable[object]:
    return (thing.place for thing in house.things.values())


@asynccontextmanager
async def open_line(url: str, token: str) -> AsyncIterator[ClientConnection]:
    """A line to Home Assistant on which one may ask. Raises Refused if the key is not good."""
    address = url.replace("http", "ws", 1) + "/api/websocket"
    secure = ssl.create_default_context() if address.startswith("wss") else None
    # It is in the same house: no proxy knows the way.
    async with connect(address, max_size=_MOST_BYTES, proxy=None, ssl=secure, open_timeout=_LIMIT) as line:
        async with asyncio.timeout(_LIMIT):
            # First comes the version of Home Assistant.
            await line.recv()
            await line.send(json.dumps({"type": "auth", "access_token": token}))
            if json.loads(await line.recv()).get("type") != "auth_ok":
                raise Refused("the key is not good")
        yield line
