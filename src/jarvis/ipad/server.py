"""The door for the iPad: a WebSocket that opens only for whoever has the code of this PC.

Both sides prove that they know it before a word is exchanged, and everything
is encrypted with it (TLS with a pre-shared key). So it does not matter who
else is in the same network.
"""

import asyncio
import json
import logging
import socket
import ssl
import time
from importlib.metadata import version
from typing import Any, Protocol

import numpy as np
from websockets.asyncio.server import ServerConnection, broadcast, serve
from websockets.exceptions import ConnectionClosed

from ..core.cloud import PROVIDERS
from ..core.events import Event, EventBus, IpadsConnected
from ..core.expert import HERE
from ..voice.sound import MIC_RATE, Samples
from . import pairing
from .board import Board, News

log = logging.getLogger(__name__)

# What both sides have to understand. It goes up when an older app could no longer cope.
PROTOCOL = 1
_WHO = "jarvis"
# The first one keeps what was said secret even from somebody who finds out the code later.
_CIPHERS = "ECDHE-PSK-CHACHA20-POLY1305:PSK-AES256-GCM-SHA384:PSK-AES128-GCM-SHA256"
# So many iPads, and what the next one is told instead of a welcome.
_MOST = 4
_FULL = 4000
_BIGGEST = 256 * 1024
# How often the iPad hears how loud it is, in seconds: enough for a smooth picture.
_LEVELS_EVERY = 0.04
_LOAD_EVERY = 2.0
# An iPad that has gone out of reach is given up after two of these, in seconds.
_STILL_THERE = 10.0
# Nobody talks longer than this in one go, in seconds.
_LONGEST = 60
_LONGEST_PAUSE = 86400


class Host(Protocol):
    """What the iPad can ask of JARVIS."""

    def say(self, text: str) -> None:
        """The user has typed something."""

    def listen(self, sound: Samples) -> None:
        """The user has said something to the iPad."""

    def overhear(self, now: bool) -> None:
        """While the user talks to the iPad, the microphone of the PC would only hear the same."""

    def quiet(self) -> bool: ...

    async def halt(self) -> None: ...

    def put_off(self, seconds: float) -> None:
        """What rings is to ring again later."""

    async def add_rule(self, text: str) -> None:
        """Something that is to be done later, in the words of the user."""

    def drop_rule(self, number: int) -> None: ...

    def pause_rule(self, number: int, now: bool) -> None: ...

    def hush(self, now: bool) -> None:
        """Whether it is not to speak by itself any more today."""

    def allow_again(self, about: str) -> None:
        """What the user did not want to hear of may be told again."""

    def turn_microphone(self, mode: str) -> None: ...

    def choose(self, wish: str) -> bool: ...

    def touch(self, id: str, action: str, value: object, agreed: bool) -> None:
        """The user has tapped something at home."""

    def plan(self, plans: list[Any] | None) -> None:
        """What the user has planned; None if that is nobody's business any more."""

    def levels(self) -> tuple[float, float]:
        """How loud it is at the microphone and at the loudspeaker, in dB."""

    async def load(self) -> News:
        """How busy the PC is."""


def context(secret: bytes) -> ssl.SSLContext:
    made = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    # With TLS 1.3 the iPad can't use a shared key.
    made.minimum_version = made.maximum_version = ssl.TLSVersion.TLSv1_2
    made.set_ciphers(_CIPHERS)
    made.set_psk_server_callback(lambda who: secret if who == _WHO else b"")
    return made


class Door:
    """Shows the iPads everything that happens, and passes on what the user wants there."""

    def __init__(self, bus: EventBus, host: Host) -> None:
        self._bus = bus
        self._host = host
        self._board = Board()
        self._visitors: set[ServerConnection] = set()
        self._voices: dict[ServerConnection, bytearray] = {}
        self._somebody = asyncio.Event()
        bus.subscribe(self._happened)

    @property
    def visitors(self) -> int:
        return len(self._visitors)

    async def open(self, code: str, port: int) -> None:
        """Lets iPads in until it is cancelled. Raises OSError if the port is taken."""
        async with serve(
            self._welcome,
            None,
            port,
            ssl=context(pairing.key(code)),
            compression=None,
            max_size=_BIGGEST,
            ping_interval=_STILL_THERE,
            ping_timeout=_STILL_THERE,
            close_timeout=1,
            server_header=None,
            logger=logging.getLogger(f"{__name__}.connection"),
        ) as server:
            # The port 0, which the tests take, stands for another one with each kind of address.
            self.port = next(s.getsockname()[1] for s in server.sockets if s.family is socket.AF_INET)
            log.info("the iPad can come in at port %d", self.port)
            async with asyncio.TaskGroup() as group:
                group.create_task(self._tell_levels())
                group.create_task(self._tell_load())

    def _happened(self, event: Event) -> None:
        if news := self._board.take(event):
            self._tell(news)

    def _tell(self, news: News) -> None:
        if self._visitors:
            broadcast(self._visitors, _written(news))

    async def _welcome(self, visitor: ServerConnection) -> None:
        if len(self._visitors) >= _MOST:
            await visitor.close(_FULL, "too many")
            return
        hello = {
            "protocol": PROTOCOL,
            "version": version("jarvis"),
            "addresses": pairing.addresses(),
            # The clock of the iPad may be wrong.
            "clock": time.time(),
        }
        # In one go with the next line, so that nothing gets lost in between.
        broadcast([visitor], _written({"hello": hello, **self._board.everything()}))
        self._visitors.add(visitor)
        self._somebody.set()
        self._bus.publish(IpadsConnected(self.visitors))
        log.info("an iPad has come in, there are %d", self.visitors)
        try:
            async for message in visitor:
                await self._hear(visitor, message)
        except ConnectionClosed:
            pass
        finally:
            self._visitors.discard(visitor)
            self._end_of_voice(visitor)
            if not self._visitors:
                self._somebody.clear()
            self._bus.publish(IpadsConnected(self.visitors))
            log.info("an iPad has left, there are %d", self.visitors)

    async def _hear(self, visitor: ServerConnection, message: str | bytes) -> None:
        if isinstance(message, bytes):
            voice = self._voices.get(visitor)
            if voice is not None and len(voice) < _LONGEST * MIC_RATE * 2:
                voice += message
            return
        try:
            wish = json.loads(message)
        except ValueError:
            wish = None
        match wish:
            case {"say": str(text)} if text.strip():
                self._host.say(text)
            case {"voice": "begin"}:
                self._voices[visitor] = bytearray()
                self._host.quiet()
                self._host.overhear(True)
            case {"voice": "end"}:
                if sound := self._end_of_voice(visitor):
                    self._host.listen(_samples(sound))
            case {"voice": "cancel"}:
                self._end_of_voice(visitor)
            case {"do": "quiet"}:
                self._host.quiet()
            case {"do": "stop"}:
                await self._host.halt()
            case {"put_off": int(seconds)} if 0 < seconds <= _LONGEST_PAUSE:
                self._host.put_off(seconds)
            case {"later": {"add": str(text)}} if text.strip():
                await self._host.add_rule(text)
            case {"later": {"drop": int(number)}}:
                self._host.drop_rule(number)
            case {"later": {"pause": int(number), "now": bool(now)}}:
                self._host.pause_rule(number, now)
            case {"suggest": {"hush": bool(now)}}:
                self._host.hush(now)
            case {"suggest": {"again": str(about)}}:
                self._host.allow_again(about)
            case {"microphone": "off" | "standby" | "open" as mode}:
                self._host.turn_microphone(mode)
            case {"home": {"id": str(id), "action": str(action), **more}}:
                self._host.touch(id, action, more.get("value"), more.get("agreed") is True)
            case {"agenda": list() | None as plans}:
                self._host.plan(plans)
            case {"prefer": str(who)} if who in (HERE, "cloud", *PROVIDERS):
                self._host.choose(who)
            case _:
                log.warning("the iPad wants something that is not known here")

    def _end_of_voice(self, visitor: ServerConnection) -> bytearray | None:
        sound = self._voices.pop(visitor, None)
        if sound is not None and not self._voices:
            self._host.overhear(False)
        return sound

    async def _tell_levels(self) -> None:
        """For the picture of the voices."""
        while True:
            await self._somebody.wait()
            if self._board.lively:
                self._tell({"levels": [round(level) for level in self._host.levels()]})
            await asyncio.sleep(_LEVELS_EVERY)

    async def _tell_load(self) -> None:
        while True:
            await self._somebody.wait()
            self._tell({"computer": await self._host.load()})
            await asyncio.sleep(_LOAD_EVERY)


def _written(news: News) -> str:
    return json.dumps(news, ensure_ascii=False, separators=(",", ":"))


def _samples(sound: bytearray) -> Samples:
    whole = memoryview(sound)[: len(sound) // 2 * 2]
    return np.frombuffer(whole, "<i2").astype(np.float32) / np.float32(32768)
