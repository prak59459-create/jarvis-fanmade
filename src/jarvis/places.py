"""Where the prefectures, cities, wards, towns and villages of Japan are.

The list is made by tools/make_places.py from the address data of Geolonia (CC BY 4.0), which is based on
the Address Base Registry of the Digital Agency of Japan.
"""

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

_LIST = Path(__file__).with_name("places.tsv")
_KIND = re.compile(r"[都道府県市区町村]$")


@dataclass(frozen=True)
class Place:
    prefecture: str
    # Empty for the prefecture itself. It is then the place from which it is governed.
    town: str
    latitude: float
    longitude: float

    @property
    def name(self) -> str:
        """As it is written in the settings."""
        return f"{self.prefecture} {self.town}".strip()


@cache
def everywhere() -> tuple[Place, ...]:
    """All of them, from north to south."""
    rows = (line.split("\t") for line in _LIST.read_text(encoding="utf-8").splitlines())
    return tuple(Place(where, town, float(north), float(east)) for where, town, north, east in rows)


def prefectures() -> list[str]:
    return list(dict.fromkeys(place.prefecture for place in everywhere()))


def towns(prefecture: str) -> list[Place]:
    return [place for place in everywhere() if place.prefecture == prefecture]


def find(name: str) -> Place | None:
    """The place that is meant: 「東京都 渋谷区」, 「横浜市」, 「札幌」 or 「大阪」."""
    name = "".join(name.split())
    if not name:
        return None
    # Of 「横浜」 in Kanagawa and the town of the same name, a city is far more likely.
    likely = sorted(everywhere(), key=lambda place: not place.town.endswith("市"))
    for says in (
        lambda place: name == place.prefecture + place.town,
        lambda place: name == place.town,
        # 「沖縄」 is the prefecture and not the city.
        lambda place: not place.town and name == _KIND.sub("", place.prefecture),
        lambda place: name == _KIND.sub("", place.town),
    ):
        if found := next((place for place in likely if says(place)), None):
            return found
    return None
