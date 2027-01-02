"""All that JARVIS can wait for, played: a home, apps that are open or not, and the weather."""

from collections.abc import Mapping
from typing import Any

from a_home import NOTICES, THINGS, home

from jarvis.core.hands import CannotDo
from jarvis.home.things import House
from jarvis.home.words import Act, NotThere, Reader, Unclear, Wish

APPS = {"steam": "Steam", "スポティファイ": "Spotify", "ディスコード": "Discord", "クローム": "Google Chrome"}


class World:
    def __init__(self, things: Mapping[str, Any] = {**THINGS, **NOTICES}, **states: str) -> None:
        self.house: House | None = home(things, **states)
        self.open: set[str] = set()
        self.rains: bool | None = False
        self.hears_of_rain = True
        self.sees_apps = True
        self._reader = Reader(lambda: self.house or House((), {}), "リビング")

    def becomes(self, **states: str) -> None:
        """Something at home is different; `__` stands for the dot."""
        assert self.house
        for id, state in states.items():
            self.house.things[id.replace("__", ".")].state = state

    async def look(self) -> None:
        pass

    def meant(self, question: str) -> Wish | None:
        try:
            wishes = self._reader.read(question)
        except (Unclear, NotThere) as why:
            raise CannotDo(str(why)) from why
        return wishes[0] if len(wishes) == 1 and wishes[0].act is Act.LOOK else None

    def app(self, said: str) -> str:
        return APPS.get(said.lower(), "")

    def is_open(self, app: str) -> bool | None:
        return app in self.open if self.sees_apps else None
