"""All programs with tools, for as long as JARVIS runs: what stands in mcp.json is started, the rest ends."""

import asyncio
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import replace
from typing import Any

from ..gateway.gateway import Part
from . import book
from .book import BookError, Plug
from .line import Line, Status
from .plugged import Plugged

# Keeps something going that has this name, and begins it again if it stops by mistake.
type Keep = Callable[[Callable[[], Coroutine[Any, Any, None]], str], asyncio.Task[None]]

_WHAT_TO_DO = {
    Status.SIGN_IN: "「道具を足す」を開いて、サインインしてください。",
    Status.KEY: "「道具を足す」を開いて、キーを入れてください。",
}


class Rack:
    def __init__(self, keep: Keep, parts: list[Part], tell: Callable[[str], None]) -> None:
        self._keep = keep
        self._parts = parts
        self._tell = tell
        self._there: dict[str, tuple[Plugged, asyncio.Task[None]]] = {}
        # The same by name, for any thread to look at
        self.lines: Mapping[str, Line] = {}
        # The user has heard of it already.
        self._told: set[tuple[str, str]] = set()

    def plug_in(self, again: str = "") -> None:
        """Does what mcp.json says now. `again`: this one begins anew, whether it has changed or not."""
        try:
            wanted = {name: plug for name, plug in book.read().items() if plug.on}
        except BookError as error:
            self._tell(str(error))
            return
        for name, (plugged, running) in list(self._there.items()):
            plug = wanted.get(name)
            if plug and name != again and _same_program(plug, plugged.line.plug):
                plugged.become(plug)
                del wanted[name]
                continue
            running.cancel()
            self._parts.remove(plugged)
            del self._there[name]
        for name, plug in wanted.items():
            line = Line(plug)
            line.changed = lambda line=line: self._look_at(line)  # type: ignore[misc]
            plugged = Plugged(line)
            self._parts.append(plugged)
            self._there[name] = plugged, self._keep(line.run, f"{name} との接続")
        self.lines = {name: plugged.line for name, (plugged, _) in self._there.items()}

    def _look_at(self, line: Line) -> None:
        name = line.plug.name
        if line.status is Status.READY:
            self._told = {told for told in self._told if told[0] != name}
        elif (name, line.why) not in self._told:
            self._told.add((name, line.why))
            self._tell(f"{name}: {line.why}{_WHAT_TO_DO.get(line.status, '')}")


def _same_program(one: Plug, other: Plug) -> bool:
    """Whether only what JARVIS makes of it is different."""
    return replace(one, words=(), allow={}, known={}) == replace(other, words=(), allow={}, known={})
