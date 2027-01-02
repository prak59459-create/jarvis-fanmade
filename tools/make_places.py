"""Makes src/jarvis/places.tsv: where every prefecture, city, ward, town and village of Japan is.

It is made from the address data of Geolonia (CC BY 4.0), which is based on
the Address Base Registry of the Digital Agency of Japan:

    curl -o ja.json https://japanese-addresses-v2.geoloniamaps.com/api/ja.json
    python tools/make_places.py ja.json
"""

import json
import sys
from pathlib import Path
from statistics import fmean
from typing import Any

_TARGET = Path(__file__).resolve().parents[1] / "src" / "jarvis" / "places.tsv"


def lines(prefectures: list[dict[str, Any]]) -> list[str]:
    made = []
    for prefecture in prefectures:
        wards: dict[str, list[dict[str, Any]]] = {}
        for city in prefecture["cities"]:
            wards.setdefault(city["city"], []).append(city)
        # Where it is governed from.
        made.append(_line(prefecture["pref"], "", prefecture["point"]))
        for name, parts in wards.items():
            middle = [fmean(part["point"][axis] for part in parts) for axis in (0, 1)]
            made.append(_line(prefecture["pref"], name, middle))
            made += [
                _line(prefecture["pref"], name + part["ward"], part["point"])
                for part in parts
                if "ward" in part
            ]
    return made


def _line(prefecture: str, name: str, point: list[float]) -> str:
    # A forecast is no more precise than two digits, which is about a kilometre.
    return f"{prefecture}\t{name}\t{point[1]:.2f}\t{point[0]:.2f}"


if __name__ == "__main__":
    made = lines(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["data"])
    _TARGET.write_text("\n".join(made) + "\n", encoding="utf-8", newline="\n")
    print(len(made), "places")
