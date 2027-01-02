"""What JARVIS says about the home: what it has done there, and how things are."""

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING

from .things import Kind, Measure, Thing
from .words import Act, Of, Setting, Wish, called_mode, is_so

if TYPE_CHECKING:
    from .deeds import Aim

# More than this nobody wants to listen to.
_MOST_NAMED = 5
_MOST_SENTENCES = 7

# How a thing is once that has been done
STATES: dict[Act, str] = {
    Act.ON: "ついています",
    Act.OFF: "消えています",
    Act.OPEN: "開いています",
    Act.CLOSE: "閉まっています",
    Act.LOCK: "かかっています",
    Act.UNLOCK: "開いています",
    Act.PLAY: "再生しています",
    Act.PAUSE: "止まっています",
}
_OPPOSITES = {
    Act.ON: Act.OFF,
    Act.OFF: Act.ON,
    Act.OPEN: Act.CLOSE,
    Act.CLOSE: Act.OPEN,
    Act.LOCK: Act.UNLOCK,
    Act.UNLOCK: Act.LOCK,
}
_DONE: dict[Act, str] = {
    Act.ON: "をつけました",
    Act.OFF: "を消しました",
    # These take a while.
    Act.OPEN: "を開けます",
    Act.CLOSE: "を閉めます",
    Act.STOP: "を止めました",
    Act.LOCK: "をかけました",
    Act.UNLOCK: "を開けました",
    Act.CLEAN: "で掃除を始めます",
    Act.RETURN: "を充電台に戻します",
    Act.PLAY: "を再生します",
    Act.PAUSE: "を一時停止しました",
    Act.NEXT: "の曲を次に進めました",
    Act.PREVIOUS: "の曲を前に戻しました",
    Act.MUTE: "を消音にしました",
    Act.UNMUTE: "の消音をやめました",
}
# What runs is turned off with another word than what shines.
_RUNS = (
    *(Kind.FAN, Kind.VENT, Kind.PURIFIER, Kind.HUMIDIFIER, Kind.DEHUMIDIFIER, Kind.VACUUM, Kind.VALVE),
    *(Kind.BOILER, Kind.CLIMATE, Kind.HEATER),
)
_UNITS = {
    Of.BRIGHTNESS: "%",
    Of.TEMPERATURE: "度",
    Of.HUMIDITY: "%",
    Of.POSITION: "%",
    Of.SPEED: "%",
    Of.VOLUME: "",
}


# What was done


def done(wish: Wish, things: Sequence[Thing], aims: Mapping[str, Sequence["Aim"]]) -> str:
    """「リビングの照明をつけました。」"""
    called = wish.called
    if wish.act is Act.RUN:
        return _ran(wish)
    if wish.settings:
        return _set(wish, things, aims)
    text = _DONE.get(wish.act, "を変えました")
    if wish.act is Act.OFF and all(thing.kind in _RUNS for thing in things):
        text = "を止めました"
    if wish.act is Act.ON and len(things) == 1 and things[0].domain == "climate" and things[0].is_known:
        mode = called_mode(things[0].state)
        if mode != things[0].state:
            return f"{called}を{mode}でつけました。"
    return f"{called}{text}。"


def _ran(wish: Wish) -> str:
    names = [thing.name for thing in wish.things]
    if len(names) == 1 and names[0].endswith(("モード", "シーン")):
        return f"{names[0]}にしました。"
    return f"{'と'.join(f'「{name}」' for name in names)}を実行しました。"


def _set(wish: Wish, things: Sequence[Thing], aims: Mapping[str, Sequence["Aim"]]) -> str:
    """「エアコンを冷房、26度にしました。」"""
    first = aims[things[0].id]
    same = all(aims[thing.id] == first for thing in things)
    if not first and len(wish.settings) == 1:
        return f"{wish.called}をつけました。"
    ends = "でつけました。" if wish.act is Act.ON else "にしました。"
    if len(wish.settings) == 1:
        only = wish.settings[0]
        aim = first[0] if first else None
        if aim is None or not same or (isinstance(aim.to, float) and not math.isfinite(aim.to)):
            return f"{wish.called}{_changed(only)}"
        limit = ""
        if aim.limited:
            limit = f"{number(float(aim.to))}{_UNITS.get(aim.of, '')}までなので、"
        if only.of in (Of.COLOUR, Of.MODE, Of.TEMPERATURE, Of.HUMIDITY):
            return f"{limit}{wish.called}を{_value(aim)}{ends}"
        return f"{limit}{wish.called}の{only.of.value}を{_value(aim)}にしました。"
    values = "、".join(_named(aim) for aim in first)
    return f"{wish.called}を{values}{ends}"


def _changed(wanted: Setting) -> str:
    """For what has no number, or not the same one for all."""
    up = (wanted.by if wanted.by is not None else wanted.to if isinstance(wanted.to, float) else 0) or 0
    match wanted.of:
        case Of.BRIGHTNESS:
            return "を明るくしました。" if up > 0 else "を暗くしました。"
        case Of.VOLUME | Of.TEMPERATURE | Of.HUMIDITY | Of.POSITION | Of.SPEED:
            return f"の{wanted.of.value}を{'上げ' if up > 0 else '下げ'}ました。"
        case _:
            return f"の{wanted.of.value}を変えました。"


def _value(aim: "Aim") -> str:
    return aim.to if isinstance(aim.to, str) else f"{number(aim.to)}{_UNITS.get(aim.of, '')}"


def _named(aim: "Aim") -> str:
    clear = aim.of in (Of.COLOUR, Of.MODE, Of.TEMPERATURE, Of.SOURCE)
    return _value(aim) if clear else f"{aim.of.value}{_value(aim)}"


def setting(wanted: Setting) -> str:
    """「26度」, as it stands in a question and in the record."""
    unit = _UNITS.get(wanted.of, "")
    if isinstance(wanted.to, str):
        return wanted.to
    if wanted.to is not None:
        if not math.isfinite(wanted.to):
            return f"{wanted.of.value}最{'大' if wanted.to > 0 else '小'}"
        return f"{'' if wanted.of is Of.TEMPERATURE else wanted.of.value}{number(wanted.to)}{unit}"
    by = wanted.by or 0
    return f"{wanted.of.value}{'+' if by > 0 else '−'}{number(abs(by))}{unit}"


def number(value: float) -> str:
    """21.4, but 22 and not 22.0."""
    return f"{round(value, 1):g}"


# How things are


def answer(wish: Wish) -> str:
    """What the user wants to know."""
    things = list(wish.things)
    if isinstance(wish.about, Measure):
        return _measured(things, wish.about)
    if isinstance(wish.about, Act) and wish.about in _OPPOSITES:
        return _whether(wish, things, wish.about)
    if len(things) == 1:
        return f"{_subject(wish, things[0])}{_is(things[0])}。"
    return _all_of_them(things)


def _subject(wish: Wish, thing: Thing) -> str:
    if thing.kind is Kind.LOCK and wish.called.endswith("鍵"):
        return f"{wish.called}は、"
    return f"{thing.spoken}は、"


def _whether(wish: Wish, things: list[Thing], state: Act) -> str:
    """Only the facts: to 「閉まってない？」 both a yes and a no can be understood in two ways."""
    # What is on or open is what one wants to hear about.
    worth = state if state in (Act.ON, Act.OPEN, Act.UNLOCK) else _OPPOSITES[state]
    unknown = [thing for thing in things if is_so(thing, worth) is None]
    those = [thing for thing in things if is_so(thing, worth)]
    others = [thing for thing in things if thing not in those and thing not in unknown]
    said = ""
    if len(things) == 1 and not unknown:
        said = f"{wish.called}は、{_word(things[0], worth if those else _OPPOSITES[worth])}。"
    elif those and others:
        rest = _word(others[0], _OPPOSITES[worth])
        said = f"{_names(those)}が{_word(those[0], worth)}。ほかは{rest}。"
    elif those:
        said = f"{wish.called}は、すべて{_word(those[0], worth)}。"
    elif others:
        said = f"{wish.called}は、すべて{_word(others[0], _OPPOSITES[worth])}。"
    if unknown:
        said += f"{_names(unknown)}の状態は分かりません。"
    return said


def _word(thing: Thing, act: Act) -> str:
    """「開いています」, and of a door that has only a lock 「鍵がかかっています」."""
    if thing.kind is Kind.LOCK:
        locked = act in (Act.CLOSE, Act.LOCK, Act.OFF)
        return "鍵がかかっています" if locked else "鍵が開いています"
    if act in (Act.LOCK, Act.UNLOCK):
        act = Act.CLOSE if act is Act.LOCK else Act.OPEN
    if act in (Act.ON, Act.OFF) and thing.kind in _RUNS:
        return "動いています" if act is Act.ON else "止まっています"
    return STATES[act]


def _names(things: Sequence[Thing]) -> str:
    names = list(dict.fromkeys(thing.spoken for thing in things))
    more = len(names) - _MOST_NAMED
    return "と".join(names[:_MOST_NAMED]) + (f"、ほか{more}か所" if more > 0 else "")


def _measured(things: Sequence[Thing], measure: Measure) -> str:
    """「リビングの温度は21.4度です。」"""
    known = [(thing, text) for thing in things if (text := measured(thing, measure))]
    if not known:
        return f"{measure.value}は、今は分かりません。"
    rooms = [thing.place for thing, _ in known]

    def where(thing: Thing) -> str:
        if thing.place is None or rooms.count(thing.place) > 1:
            return thing.spoken
        return thing.place.name

    if len(known) == 1:
        thing, text = known[0]
        if thing.place is None:
            return f"{thing.name}は{text}です。"
        return f"{thing.place.name}の{measure.value}は{text}です。"
    shown = known[:_MOST_SENTENCES]
    return f"{measure.value}は、{'、'.join(f'{where(thing)}が{text}' for thing, text in shown)}です。"


_SAID_UNITS = {
    "°C": "度",
    "°F": "度（華氏）",
    "ppm": "ppm",
    "%": "%",
    "µg/m³": "マイクログラム",
    "lx": "ルクス",
}


def measured(thing: Thing, measure: Measure) -> str:
    """「21.4度」; empty if it is not known."""
    if thing.kind is Kind.MEASURE:
        value, unit = thing.state if thing.is_known else None, str(thing.about.get("unit_of_measurement", ""))
    else:
        key = "current_temperature" if measure is Measure.TEMPERATURE else "current_humidity"
        value, unit = thing.about.get(key), "°C" if measure is Measure.TEMPERATURE else "%"
    try:
        return f"{number(float(value))}{_SAID_UNITS.get(unit, unit)}" if value is not None else ""
    except ValueError:
        return ""


def _all_of_them(things: list[Thing]) -> str:
    """A room, or all of a kind. What is alike is said together."""
    things.sort(key=lambda thing: _ORDER.index(thing.kind) if thing.kind in _ORDER else len(_ORDER))
    sentences: list[str] = []
    alike: dict[tuple[Kind, str], list[Thing]] = {}
    for thing in things:
        if thing.kind in (Kind.SCENE, Kind.BUTTON) or not thing.is_known:
            continue
        alike.setdefault((thing.kind, _is(thing)), []).append(thing)
    of_a_kind = [kind for kind, _ in alike]
    for (kind, text), those in alike.items():
        if len(those) > 1 and of_a_kind.count(kind) == 1:
            sentences.append(f"{kind.value}は、すべて{text}。")
        else:
            sentences.append(f"{_names(those)}は、{text}。")
    if not sentences:
        return "今は、どうなっているか分かりません。"
    return "".join(sentences[:_MOST_SENTENCES])


_ORDER = (
    *(Kind.DOOR, Kind.LOCK, Kind.GARAGE, Kind.GATE, Kind.WINDOW, Kind.LEAK, Kind.SMOKE, Kind.GAS),
    Kind.MEASURE,
    *(Kind.CLIMATE, Kind.LIGHT, Kind.CURTAIN, Kind.BLIND, Kind.SHUTTER, Kind.TV, Kind.SPEAKER),
)


def _is(thing: Thing) -> str:
    """How it is, in a few words."""
    if not thing.is_known:
        return "応答がありません" if not thing.there else "今は分かりません"
    about, state = thing.about, thing.state
    match thing.domain:
        case "person":
            where = {"home": "家", "not_home": ""}.get(state, f"「{state}」")
            return f"{where}にいます" if where else "外出しています"
        case "sensor":
            return f"{measured(thing, thing.measure or Measure.TEMPERATURE)}です"
        case "binary_sensor":
            return _noticed(thing.kind, state == "on")
        case "light" if state == "on":
            bright = about.get("brightness")
            percent = f"明るさ{round(bright / 2.55)}%で" if isinstance(bright, int | float) else ""
            return f"{percent}ついています"
        case "climate" if state != "off":
            to = about.get("temperature")
            degrees = f"、設定{number(to)}度" if isinstance(to, int | float) else ""
            room = about.get("current_temperature")
            now = f"。室温は{number(room)}度です" if isinstance(room, int | float) else "います"
            text = f"{called_mode(state)}{degrees}で動いて"
            return f"{text}います{now}" if now != "います" else f"{text}{now}"
        case "cover" | "valve":
            moving = {"opening": "開いているところです", "closing": "閉まっているところです"}
            if state in moving:
                return moving[state]
            position = about.get("current_position")
            if state == "open" and isinstance(position, int | float) and 0 < position < 100:
                return f"{number(position)}%開いています"
            return STATES[Act.OPEN if state == "open" else Act.CLOSE]
        case "lock":
            moving = {"locking": "鍵がかかるところです", "unlocking": "鍵が開くところです"}
            if state == "jammed":
                return "鍵が途中で止まっています"
            return moving.get(state) or _word(thing, Act.LOCK if state == "locked" else Act.UNLOCK)
        case "media_player":
            title = about.get("media_title")
            if state == "playing":
                return f"「{title}」を再生しています" if title else "再生しています"
            if state == "paused":
                return "一時停止しています"
        case "vacuum":
            words = {
                "docked": "充電台にいます",
                "cleaning": "掃除しています",
                "returning": "充電台に戻るところです",
                "paused": "途中で止まっています",
                "error": "エラーで止まっています",
            }
            return words.get(state, "止まっています")
        case _:
            pass
    return _word(thing, Act.ON if is_so(thing, Act.ON) else Act.OFF)


def _noticed(kind: Kind, on: bool) -> str:
    match kind:
        case Kind.MOTION:
            return "人の動きがあります" if on else "人の動きはありません"
        case Kind.LEAK:
            return "水漏れがあります" if on else "水漏れはありません"
        case Kind.SMOKE:
            return "煙を検知しています" if on else "異常はありません"
        case Kind.GAS:
            return "ガスを検知しています" if on else "異常はありません"
        case Kind.LOCK:
            return "鍵が開いています" if on else "鍵がかかっています"
        case _:
            return STATES[Act.OPEN if on else Act.CLOSE]


def state(thing: Thing) -> str:
    """The same for a line on a screen, or for the expert: 「明るさ60%でついています」"""
    return _is(thing)


def brief(thing: Thing) -> str:
    """The same in one or two words, for a small field on a screen."""
    about, state = thing.about, thing.state
    if not thing.is_known:
        return "応答なし" if not thing.there else ""
    match thing.domain:
        case "sensor":
            try:
                return f"{number(float(state))}{_SHORT_UNITS.get(unit := _unit(thing), f' {unit}')}"
            except ValueError:
                return state
        case "person":
            return {"home": "在宅", "not_home": "外出中"}.get(state, state)
        case "light" if state == "on":
            bright = about.get("brightness")
            return f"{round(bright / 2.55)}%" if isinstance(bright, int | float) else "オン"
        case "climate" if state != "off":
            to = about.get("temperature")
            return (
                f"{called_mode(state)} {number(to)}°" if isinstance(to, int | float) else called_mode(state)
            )
        case "cover" | "valve":
            position = about.get("current_position")
            if state in ("opening", "closing"):
                return "開いています…" if state == "opening" else "閉まっています…"
            if state == "open" and isinstance(position, int | float) and 0 < position < 100:
                return f"{number(position)}% 開"
            return "開" if state == "open" else "閉"
        case "lock":
            words = {"locked": "施錠", "unlocked": "解錠", "locking": "施錠中…", "unlocking": "解錠中…"}
            return words.get(state, "異常" if state == "jammed" else state)
        case "media_player" if state in ("playing", "paused"):
            return str(about.get("media_title") or ("再生中" if state == "playing" else "一時停止"))
        case "vacuum":
            words = {"docked": "充電台", "cleaning": "掃除中", "returning": "戻り中", "error": "エラー"}
            return words.get(state, "停止")
        case "binary_sensor":
            on = state == "on"
            match thing.kind:
                case Kind.MOTION:
                    return "人あり" if on else "人なし"
                case Kind.LEAK | Kind.SMOKE | Kind.GAS:
                    return "検知" if on else "異常なし"
                case Kind.LOCK:
                    return "解錠" if on else "施錠"
                case _:
                    return "開" if on else "閉"
        case _:
            pass
    return "オン" if is_so(thing, Act.ON) else "オフ"


_SHORT_UNITS = {"°C": "°", "%": "%", "": ""}


def _unit(thing: Thing) -> str:
    return str(thing.about.get("unit_of_measurement") or "")


def listing(things: Iterable[Thing]) -> list[str]:
    """The home by rooms, one line each, for the expert to read."""
    rooms: dict[str, list[str]] = {}
    for thing in things:
        if thing.kind is Kind.SCENE:
            rooms.setdefault("シーン", []).append(thing.name)
        elif thing.kind is not Kind.BUTTON:
            room = thing.place.name if thing.place else "そのほか"
            sort = "" if thing.kind.value in thing.name else f"（{thing.kind.value}）"
            how = _is(thing)
            # Even at rest it knows how warm the room is.
            warm = measured(thing, Measure.TEMPERATURE) if thing.kind is Kind.CLIMATE else ""
            if warm and "室温" not in how:
                how += f"。室温は{warm}です"
            rooms.setdefault(room, []).append(f"{thing.name}{sort}={how}")
    return [f"- {room}: {'、'.join(lines)}" for room, lines in rooms.items()]
