"""An evening with JARVIS that is only played: what is said to it about later, and what it answers."""

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from a_world import World

from jarvis import weather
from jarvis.agenda import Agenda
from jarvis.core.hands import Deed, Leave
from jarvis.gateway.gateway import Gateway
from jarvis.gateway.record import Record
from jarvis.home.home import Home
from jarvis.home.link import Status
from jarvis.routines.routines import Routines
from jarvis.routines.rules import Rule, Rules
from jarvis.routines.words import Reader
from jarvis.store import open_store

# A Wednesday
NOW = datetime(2027, 1, 6, 15, 20)
LIVING_LIGHTS = ("light.ceiling", "light.stand")
_BECOMES = {
    **{"turn_on": "on", "turn_off": "off", "lock": "locked", "unlock": "unlocked"},
    **{"open_cover": "open", "close_cover": "closed"},
}


class Link:
    """The home, which does what it is told and says nothing."""

    status = Status.ONLINE

    def __init__(self, world: World) -> None:
        self.world = world
        self.told: list[str] = []

    @property
    def house(self) -> Any:
        return self.world.house

    async def call(self, service: str, data: Any, things: Sequence[str] = ()) -> str:
        self.told.append(f"{service} {', '.join(things)}")
        does = service.partition(".")[2]
        for thing in (self.house.things[id] for id in things):
            thing.state = _BECOMES.get(does, data.get("hvac_mode", thing.state))
            thing.about = {**thing.about, **data}
        return ""

    async def until(self, so: Any, limit: float) -> bool:
        return True

    def changed_by(self, mark: str) -> set[str]:
        return set()


class Evening:
    def __init__(self, folder: Path) -> None:
        self.now = NOW
        self.world = World()
        self.link = Link(self.world)
        self.allowed = {"home": Leave.GIVEN, "locks": Leave.ASK}
        self.store = open_store(folder / "jarvis.db")
        self.gateway = Gateway(Record(self.store), lambda: self.allowed)
        self.plans = Agenda()
        self.here: tuple[float, float] | None = (35.66, 139.7)
        reader = Reader(self.gateway, self.world, here=lambda: self.here, plans=lambda: self.plans.now)
        self.rules = Rules(self.store)
        self.routines = Routines(self.rules, reader, self.world, now=lambda: self.now)
        self.sky = weather.Sky()
        day = weather.Day(61, 12, 4, 70)
        self.sky.now = weather.Weather("東京都 渋谷区", 3, 9.5, day, day)
        self.home = Home(self.link, "リビング")  # type: ignore[arg-type]
        self.gateway.parts += [self.routines, self.home, self.sky, self.plans]

    def deed(self, text: str) -> Deed | None:
        return self.gateway.grasp(text)

    async def says(self, text: str, *, agreed: bool = False) -> str:
        """What JARVIS says to this; the question if it asks first."""
        deed = self.deed(text)
        assert deed, f"{text} is not understood"
        if deed.leave is Leave.ASK and not agreed:
            return f"? {deed.question}"
        return (await self.gateway.perform(deed, wish=text, agreed=agreed)).said

    async def takes_back(self, text: str) -> str:
        """The same, and then it is taken back."""
        deed = self.deed(text)
        assert deed
        done = await self.gateway.perform(deed, wish=text, agreed=True)
        assert done.undo
        return (await done.undo.do()).said

    @property
    def rule(self) -> Rule:
        (rule,) = self.rules.all
        return rule
