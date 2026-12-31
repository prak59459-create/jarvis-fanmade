"""The home for a screen: every room with what is in it, and what a tap on it does. For the window and the iPad."""

import math
from typing import Any

from . import talk
from .deeds import GUARDED, scale
from .link import Link
from .things import Kind, Measure, Thing
from .words import MODES, Act, Of, Setting, called_mode, can, is_so

# What tells something about the whole room stands next to its name.
_OF_THE_ROOM = (Measure.TEMPERATURE, Measure.HUMIDITY)
_ORDER = (
    *(Kind.LIGHT, Kind.CLIMATE, Kind.HEATER, Kind.TV, Kind.SPEAKER, Kind.CURTAIN, Kind.BLIND, Kind.SHUTTER),
    *(Kind.LOCK, Kind.DOOR, Kind.WINDOW, Kind.GARAGE, Kind.GATE, Kind.FAN, Kind.VENT, Kind.PURIFIER),
    *(Kind.HUMIDIFIER, Kind.DEHUMIDIFIER, Kind.VACUUM, Kind.PLUG),
)
# What a tap does to something that is on, and to something that is off
_TAPS: dict[str, tuple[Act, Act]] = {
    "cover": (Act.CLOSE, Act.OPEN),
    "valve": (Act.CLOSE, Act.OPEN),
    "lock": (Act.LOCK, Act.UNLOCK),
    "vacuum": (Act.RETURN, Act.CLEAN),
}
_ACTIONS = {Act.RETURN: "return_to_base", Act.RUN: "run_scene"}
_LEVELS: dict[str, tuple[Of, str, str]] = {
    "light": (Of.BRIGHTNESS, "set_brightness", "%"),
    "climate": (Of.TEMPERATURE, "set_temperature", "°"),
    "water_heater": (Of.TEMPERATURE, "set_temperature", "°"),
    "cover": (Of.POSITION, "set_position", "%"),
    "fan": (Of.SPEED, "set_speed", "%"),
    "media_player": (Of.VOLUME, "set_volume", ""),
    "humidifier": (Of.HUMIDITY, "set_humidity", "%"),
}

# As long as there is no Home Assistant
NOTHING: dict[str, Any] = {"status": "none", "name": "", "room": "", "rooms": [], "scenes": []}


def shown(link: Link, room: str = "") -> dict[str, Any]:
    """All of it as plain data."""
    rooms: dict[str, dict[str, Any]] = {
        place.name: {"name": place.name, "about": "", "things": []} for place in link.house.places
    }
    scenes = []
    for thing in sorted(link.house.things.values(), key=_place_in_line):
        if thing.kind in (Kind.SCENE, Kind.BUTTON):
            scenes.append({"id": thing.id, "name": thing.name, "action": _action(Act.RUN)})
            continue
        name = thing.place.name if thing.place else "そのほか"
        entry = rooms.setdefault(name, {"name": name, "about": "", "things": []})
        if thing.measure in _OF_THE_ROOM and thing.place:
            if value := talk.brief(thing):
                entry["about"] = f"{entry['about']}  {value}".strip()
        else:
            entry["things"].append(tile(thing))
    return {
        "status": link.status.value,
        "name": link.name,
        "room": room,
        "rooms": [entry for entry in rooms.values() if entry["things"] or entry["about"]],
        "scenes": scenes,
    }


def tile(thing: Thing) -> dict[str, Any]:
    """One thing: how it is, and what can be done with it."""
    on, tap = is_on(thing), _tap(thing)
    told: dict[str, Any] = {
        "id": thing.id,
        "name": thing.name,
        "kind": thing.kind.name.lower(),
        "on": on,
        "text": talk.brief(thing),
        "tap": _action(tap) if tap else None,
        # A tap opens the house, so it takes a second one.
        "asks": thing.kind in GUARDED and tap in (Act.OPEN, Act.UNLOCK),
    }
    if level := _level(thing):
        told["level"] = level
    if thing.domain == "climate":
        choices = [word for word in dict.fromkeys(MODES.values()) if can(thing, Act.SET, [_mode(word)])]
        told["modes"] = {"action": "set_mode", "value": called_mode(thing.state), "choices": choices}
    return told


def is_on(thing: Thing) -> bool | None:
    """Whether it shines, runs, or stands open."""
    if thing.domain == "sensor" or not thing.is_known:
        return None
    if thing.domain in ("cover", "lock", "binary_sensor"):
        return is_so(thing, Act.OPEN)
    return is_so(thing, Act.ON)


def _tap(thing: Thing) -> Act | None:
    if not thing.is_known or thing.domain in ("sensor", "binary_sensor", "alarm_control_panel"):
        return None
    when_on, when_off = _TAPS.get(thing.domain, (Act.OFF, Act.ON))
    act = when_on if is_on(thing) else when_off
    return act if can(thing, act) else None


def _level(thing: Thing) -> dict[str, Any] | None:
    if thing.domain not in _LEVELS or not thing.is_known:
        return None
    of, action, unit = _LEVELS[thing.domain]
    if not can(thing, Act.SET, [Setting(of, 50.0)]):
        return None
    low, high, step, now = scale(thing, of)
    if thing.domain in ("light", "fan") and not is_on(thing):
        now = low = 0.0
    return {
        "name": of.value,
        "action": action,
        "value": None if now is None else round(now, 1),
        "low": low,
        "high": high,
        "step": step if math.isfinite(step) else 1,
        "unit": unit,
    }


def _mode(word: str) -> Setting:
    return Setting(Of.MODE, word)


def _action(act: Act) -> str:
    return _ACTIONS.get(act, act.value)


def _place_in_line(thing: Thing) -> tuple[int, str]:
    return (_ORDER.index(thing.kind) if thing.kind in _ORDER else len(_ORDER), thing.name)
