"""From a wish to a deed: what Home Assistant is told to do, and what the user hears about it."""

import asyncio
import json
import logging
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, Protocol

from ..core.hands import CannotDo, Deed, Done
from . import talk
from .things import House, Kind, Thing
from .words import WARMTH, Act, Of, Setting, Wish, is_so, mode_of

log = logging.getLogger(__name__)

# The permissions, see [allow] in config.toml
USUAL = "home"
LOCKS = "locks"

# How long a thing may take until it is seen to have done what it was told. A lock turns slowly.
_PATIENCE = 5.0
_LOCK_PATIENCE = 15.0


class HomeError(Exception):
    """Home Assistant did not do it; the message is what it says about that."""


class Line(Protocol):
    """The connection to Home Assistant, as far as it is needed here."""

    @property
    def house(self) -> House: ...

    async def call(self, service: str, data: Mapping[str, Any], things: Sequence[str] = ()) -> str:
        """Has something done. Returns what the changes that come of it can be known by."""

    async def until(self, so: Callable[[], bool], limit: float) -> bool:
        """Waits until that is so; False if it takes longer than the limit."""

    def changed_by(self, mark: str) -> set[str]:
        """What has changed because of something that was done."""


@dataclass(frozen=True)
class Aim:
    """What one value of a thing is going to be."""

    of: Of
    to: float | str
    # It goes no further, though the user wanted more.
    limited: bool = False


def deed(line: Line, wishes: Sequence[Wish]) -> Deed:
    """All that the user wants in one sentence."""
    if all(wish.act is Act.LOOK for wish in wishes):
        return Deed(f"{wishes[0].called}を確認する", lambda: _look(wishes), USUAL, looks=True)
    what = "、".join(_what(wish) for wish in wishes)
    opens = [wish for wish in wishes if _opens_the_house(line.house, wish)]
    question = f"{_what(opens[0], 'てもよろしいですか。')}" if opens else ""

    async def do() -> Done:
        done = [await _do(line, wish) for wish in wishes]
        undo = [each.undo for each in done if each.undo]
        return Done("".join(each.said for each in done), _all(undo) if undo else None)

    return Deed(what, do, LOCKS if opens else USUAL, question=question)


async def _look(wishes: Sequence[Wish]) -> Done:
    return Done("".join(talk.answer(wish) for wish in wishes))


def _all(deeds: list[Deed]) -> Deed:
    async def do() -> Done:
        for each in reversed(deeds):
            await each.do()
        return Done("元に戻しました。")

    guarded = [each for each in deeds if each.sort == LOCKS]
    first = (guarded or deeds)[0]
    return replace(first, do=do)


def _opens_the_house(house: House, wish: Wish) -> bool:
    """Whether somebody could come in afterwards."""
    things = list(wish.things)
    if wish.act is Act.RUN:
        things = [house.things[id] for scene in things for id in _within(scene) if id in house.things]
        return any(thing.kind in GUARDED for thing in things)
    opens = wish.act in (Act.OPEN, Act.UNLOCK) or any(s.of is Of.POSITION for s in wish.settings)
    return opens and any(thing.kind in GUARDED for thing in things)


GUARDED = (Kind.LOCK, Kind.GARAGE, Kind.GATE, Kind.DOOR)


def _within(scene: Thing) -> Iterable[str]:
    inside = scene.about.get("entity_id") or ()
    return (inside,) if isinstance(inside, str) else inside


# Doing it


async def _do(line: Line, wish: Wish) -> Done:
    if wish.act is Act.LOOK:
        return Done(talk.answer(wish))
    things = _concerned(wish)
    gone = [thing for thing in things if not thing.there]
    if len(gone) == len(things):
        raise CannotDo(f"{wish.called}につながりません。電源が入っているか確認してください。")
    things = [thing for thing in things if thing.there]
    if not wish.settings and wish.act in _SEEN:
        # Whoever only assumes how a thing is, as with a remote control, may be wrong.
        left = [t for t in things if not is_so(t, wish.act) or t.about.get("assumed_state")]
        if not left:
            return Done(f"{wish.called}は、もう{talk.STATES[wish.act]}。")
        things = left
    before = {thing.id: _state(thing) for thing in things}
    if wish.act is Act.RUN:
        before = {thing.id: _state(thing) for thing in line.house.things.values() if _can_be_restored(thing)}
    aims = {thing.id: [aim for s in wish.settings if (aim := _aim(thing, s))] for thing in things}
    stages = [_steps(thing, wish, aims[thing.id]) for thing in things]
    mark = ""
    try:
        for stage in range(max(map(len, stages))):
            orders: dict[tuple[str, str], list[str]] = {}
            for thing, steps in zip(things, stages, strict=True):
                if stage < len(steps):
                    service, data = steps[stage]
                    orders.setdefault((service, json.dumps(data)), []).append(thing.id)
            marks = await asyncio.gather(
                *(line.call(service, json.loads(data), ids) for (service, data), ids in orders.items())
            )
            mark = marks[0]
    except HomeError as error:
        log.warning("%s: Home Assistant says: %s", _what(wish), error)
        raise CannotDo(f"{wish.called}を操作できませんでした。") from error
    late = await _not_yet(line, wish, things)
    said = talk.done(wish, things, aims)
    if late:
        names = "と".join(dict.fromkeys(thing.spoken for thing in late))
        said = "" if len(late) == len(things) else said
        said += f"{names}に伝えましたが、まだ変わったと確認できません。"
    if gone:
        said += f"{'と'.join(thing.spoken for thing in gone)}にはつながりません。"
    return Done(said, _undo(line, wish, before, mark))


def _concerned(wish: Wish) -> list[Thing]:
    """「電気を暗くして」 is about those that are on, if any is."""
    if wish.act is Act.SET and len(wish.things) > 1:
        return [thing for thing in wish.things if is_so(thing, Act.ON)] or list(wish.things)
    return list(wish.things)


# What can be seen to have been done
_SEEN = (Act.ON, Act.OFF, Act.OPEN, Act.CLOSE, Act.LOCK, Act.UNLOCK, Act.PLAY, Act.PAUSE)


async def _not_yet(line: Line, wish: Wish, things: Sequence[Thing]) -> list[Thing]:
    """Those that have not done it, as far as one can see, after all the time that it takes."""
    if wish.act not in _SEEN:
        return []
    watched = [thing for thing in things if not thing.about.get("assumed_state")]
    turning = any(thing.kind is Kind.LOCK for thing in watched)

    def missing() -> list[Thing]:
        return [thing for thing in watched if not _has(thing, wish.act)]

    await line.until(lambda: not missing(), _LOCK_PATIENCE if turning else _PATIENCE)
    return missing()


def _has(thing: Thing, act: Act) -> bool:
    if thing.kind is Kind.LOCK and act in (Act.LOCK, Act.UNLOCK):
        # Half way there is not there.
        return thing.state in (("locked",) if act is Act.LOCK else ("unlocked", "open"))
    return bool(is_so(thing, act))


# Values


def _aim(thing: Thing, setting: Setting) -> Aim | None:
    """What it comes to for this thing; None if it only has to be turned on."""
    if isinstance(setting.to, str):
        return Aim(setting.of, setting.to)
    low, high, step, now = scale(thing, setting.of)
    if setting.to is not None:
        wanted = setting.to
    elif now is None:
        if setting.of in (Of.BRIGHTNESS, Of.SPEED) and (setting.by or 0) > 0:
            return None
        if setting.of is Of.VOLUME:
            return Aim(setting.of, math.copysign(math.inf, setting.by or 1))
        raise CannotDo(
            f"{thing.spoken}の{setting.of.value}が今いくつか分かりません。いくつにするか、数で教えてください。"
        )
    else:
        wanted = now + (setting.by or 0)
        # From 22.3 it goes to 23, and not to 23.3.
        wanted = round(wanted / step) * step
    to = min(max(wanted, low), high)
    return Aim(setting.of, round(to, 1), limited=math.isfinite(wanted) and to != wanted)


def scale(thing: Thing, of: Of) -> tuple[float, float, float, float | None]:
    """The least, the most, one step, and how it is just now."""
    about, on = thing.about, is_so(thing, Act.ON)

    def number(name: str, otherwise: float) -> float:
        value = about.get(name)
        return float(value) if isinstance(value, int | float) else otherwise

    def now(name: str, by: float = 1) -> float | None:
        value = about.get(name)
        return float(value) * by if isinstance(value, int | float) else None

    match of:
        case Of.BRIGHTNESS:
            return 1, 100, 1, now("brightness", 100 / 255) if on else None
        case Of.TEMPERATURE:
            step = number("target_temp_step", 1) or 1
            return number("min_temp", 16), number("max_temp", 30), step, now("temperature")
        case Of.HUMIDITY:
            return number("min_humidity", 0), number("max_humidity", 100), 5, now("humidity")
        case Of.VOLUME:
            return 0, 100, 1, now("volume_level", 100)
        case Of.SPEED:
            return 1, 100, 1, (now("percentage") or None) if on else None
        case _:
            return 0, 100, 1, now("current_position")


# Orders

type _Step = tuple[str, dict[str, Any]]

_RGB = {
    "赤": (255, 0, 0),
    "青": (0, 0, 255),
    "緑": (0, 255, 0),
    "黄色": (255, 220, 0),
    "オレンジ": (255, 120, 0),
    "紫": (160, 0, 255),
    "ピンク": (255, 80, 160),
    "水色": (80, 200, 255),
}


def _steps(thing: Thing, wish: Wish, aims: Sequence[Aim]) -> list[_Step]:
    """What Home Assistant is to do with this thing, one after the other."""
    domain, features = thing.domain, int(thing.about.get("supported_features") or 0)
    match wish.act:
        case Act.ON | Act.SET if wish.settings:
            return _set(thing, aims, turn_on=wish.act is Act.ON)
        case Act.ON:
            return _turn_on(thing)
        case Act.OFF:
            return _turn_off(thing)
        case Act.OPEN | Act.CLOSE:
            return [(f"{domain}.{wish.act}_{domain}", {})]
        case Act.LOCK | Act.UNLOCK:
            return [(f"lock.{wish.act}", {})]
        case Act.STOP if domain in ("cover", "valve"):
            return [(f"{domain}.stop_{domain}", {})]
        case Act.STOP if domain == "vacuum":
            return [("vacuum.stop" if features & 8 else "vacuum.pause", {})]
        case Act.STOP | Act.PAUSE if domain == "media_player":
            return [("media_player.media_pause", {})] if features & 1 else _turn_off(thing)
        case Act.STOP:
            return _turn_off(thing)
        case Act.CLEAN:
            return [("vacuum.start", {})]
        case Act.RETURN:
            return [("vacuum.return_to_base", {})]
        case Act.PLAY:
            return [("media_player.media_play", {})]
        case Act.NEXT | Act.PREVIOUS:
            return [(f"media_player.media_{wish.act}_track", {})]
        case Act.MUTE | Act.UNMUTE:
            return [("media_player.volume_mute", {"is_volume_muted": wish.act is Act.MUTE})]
        case _:
            press = domain in ("button", "input_button")
            return [(f"{domain}.press", {})] if press else _turn_on(thing)


def _turn_on(thing: Thing) -> list[_Step]:
    match thing.domain:
        case "climate":
            if mode := usual_mode(thing):
                return [("climate.set_hvac_mode", {"hvac_mode": mode})]
            return [("climate.turn_on", {})]
        case "vacuum":
            return [("vacuum.start", {})]
        case "valve":
            return [("valve.open_valve", {})]
        case domain:
            return [(f"{domain}.turn_on", {})]


def _turn_off(thing: Thing) -> list[_Step]:
    match thing.domain:
        case "climate":
            return [("climate.set_hvac_mode", {"hvac_mode": "off"})]
        case "vacuum":
            return [("vacuum.return_to_base", {})]
        case "valve":
            return [("valve.close_valve", {})]
        case domain:
            return [(f"{domain}.turn_off", {})]


def _set(thing: Thing, aims: Sequence[Aim], *, turn_on: bool) -> list[_Step]:
    steps: list[_Step] = []
    values = {aim.of: aim.to for aim in aims}
    if thing.domain == "light":
        light: dict[str, Any] = {}
        if (percent := values.get(Of.BRIGHTNESS)) is not None:
            light["brightness_pct"] = percent
        if (colour := values.get(Of.COLOUR)) is not None:
            light |= _coloured(thing, str(colour))
        return [("light.turn_on", light)]
    on = is_so(thing, Act.ON)
    if thing.domain == "climate" and (Of.MODE in values or Of.TEMPERATURE in values):
        mode = mode_of(thing, str(values[Of.MODE])) if Of.MODE in values else None
        # 「26度にして」, and it is off
        if mode or not on:
            steps += [("climate.set_hvac_mode", {"hvac_mode": mode})] if mode else _turn_on(thing)
    elif (turn_on or not aims) and not on:
        steps += _turn_on(thing)
    for of, to in values.items():
        match of:
            case Of.TEMPERATURE:
                steps.append((f"{thing.domain}.set_temperature", {"temperature": to}))
            case Of.HUMIDITY:
                steps.append((f"{thing.domain}.set_humidity", {"humidity": round(float(to))}))
            case Of.VOLUME if not math.isfinite(float(to)):
                steps.append((f"media_player.volume_{'up' if float(to) > 0 else 'down'}", {}))
            case Of.VOLUME:
                steps.append(("media_player.volume_set", {"volume_level": float(to) / 100}))
            case Of.POSITION:
                service = f"{thing.domain}.set_{thing.domain}_position"
                steps.append((service, {"position": round(float(to))}))
            case Of.SPEED:
                steps.append(("fan.set_percentage", {"percentage": round(float(to))}))
            case Of.SOURCE:
                steps.append(("media_player.select_source", {"source": to}))
            case _:
                pass
    return steps


def _coloured(thing: Thing, colour: str) -> dict[str, Any]:
    if (kelvin := WARMTH.get(colour)) is None:
        return {"rgb_color": _RGB[colour]}
    low, high = thing.about.get("min_color_temp_kelvin"), thing.about.get("max_color_temp_kelvin")
    return {"color_temp_kelvin": min(max(kelvin, low or kelvin), high or kelvin)}


# In which months one heats and cools, if nothing in the room tells how warm it is
_COLD, _WARM = (11, 12, 1, 2, 3), (6, 7, 8, 9)


def usual_mode(thing: Thing) -> str | None:
    """How to run an air conditioner that is off when the user does not say. None: as it likes."""
    now, month = thing.about.get("current_temperature"), date.today().month
    if isinstance(now, int | float):
        word = "暖房" if now < 22 else "冷房" if now >= 26 else ""
    else:
        word = "暖房" if month in _COLD else "冷房" if month in _WARM else ""
    return mode_of(thing, word) if word else None


# Taking it back

# What Home Assistant knows how to bring back to a state that it had
_RESTORED = (
    *("light", "switch", "input_boolean", "fan", "climate", "cover", "humidifier", "media_player"),
    *("water_heater", "valve", "lock"),
)


def _can_be_restored(thing: Thing) -> bool:
    return thing.domain in _RESTORED and thing.is_known


def _state(thing: Thing) -> dict[str, Any]:
    return {"state": thing.state, **thing.about}


def _undo(line: Line, wish: Wish, before: Mapping[str, dict[str, Any]], mark: str) -> Deed | None:
    house = line.house
    if wish.act in (Act.NEXT, Act.PREVIOUS, Act.RETURN) or not before:
        return None
    if wish.act is Act.RUN and all(thing.kind is Kind.BUTTON for thing in wish.things):
        return None
    if wish.act is Act.CLEAN or all(thing.domain == "vacuum" for thing in wish.things):
        back = Wish(Act.RETURN, wish.things, wish.called)
        return deed(line, [back]) if wish.act in (Act.CLEAN, Act.ON, Act.RUN) else None

    async def do() -> Done:
        states = dict(before)
        if wish.act is Act.RUN:
            touched = {id for scene in wish.things for id in _within(scene)} | line.changed_by(mark)
            states = {id: state for id, state in before.items() if id in touched}
        states = {id: s for id, s in states.items() if s["state"] not in ("unavailable", "unknown")}
        if not states:
            raise CannotDo("元に戻せるものがありません。")
        try:
            await line.call("scene.apply", {"entities": states})
        except HomeError as error:
            raise CannotDo("元に戻せませんでした。") from error
        return Done("元に戻しました。")

    # To take back a turned key is to open the door.
    opened = [
        house.things[id]
        for id, state in before.items()
        if id in house.things
        and house.things[id].kind in GUARDED
        and state["state"] in ("unlocked", "open", "opening", "unlocking")
    ]
    guarded = bool(opened) and wish.act is not Act.RUN
    question = f"{opened[0].spoken}を開けてもよろしいですか。" if guarded else ""
    return Deed(f"元に戻す（{_what(wish)}）", do, LOCKS if guarded else USUAL, question=question)


# Words

_VERBS: dict[Act, tuple[str, str]] = {
    # As it stands in the record, and before 「てもよろしいですか」
    Act.ON: ("をつける", "をつけ"),
    Act.OFF: ("を消す", "を消し"),
    Act.OPEN: ("を開ける", "を開け"),
    Act.CLOSE: ("を閉める", "を閉め"),
    Act.STOP: ("を止める", "を止め"),
    Act.LOCK: ("をかける", "をかけ"),
    Act.UNLOCK: ("を開ける", "を開け"),
    Act.RUN: ("を実行する", "を実行し"),
    Act.CLEAN: ("で掃除する", "で掃除し"),
    Act.RETURN: ("を充電台に戻す", "を充電台に戻し"),
    Act.PLAY: ("を再生する", "を再生し"),
    Act.PAUSE: ("を一時停止する", "を一時停止し"),
    Act.NEXT: ("の曲を次に進める", "の曲を次に進め"),
    Act.PREVIOUS: ("の曲を前に戻す", "の曲を前に戻し"),
    Act.MUTE: ("を消音にする", "を消音にし"),
    Act.UNMUTE: ("の消音をやめる", "の消音をやめ"),
}


def _what(wish: Wish, ending: str = "") -> str:
    """「玄関の鍵を開ける」"""
    if wish.settings and wish.act in (Act.SET, Act.ON):
        wanted = "、".join(talk.setting(setting) for setting in wish.settings)
        return f"{wish.called}を{wanted}にし{ending}" if ending else f"{wish.called}を{wanted}にする"
    if wish.act is Act.LOOK:
        return f"{wish.called}を確認する"
    plain, before = _VERBS.get(wish.act, ("を変える", "を変え"))
    return f"{wish.called}{before}{ending}" if ending else f"{wish.called}{plain}"
