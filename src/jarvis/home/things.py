"""The home as JARVIS sees it: its rooms, and the things in them that it may use."""

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Kind(StrEnum):
    """What somebody would call a thing without its name. The value is the word that JARVIS uses."""

    LIGHT = "照明"
    CLIMATE = "エアコン"
    CURTAIN = "カーテン"
    BLIND = "ブラインド"
    SHUTTER = "シャッター"
    AWNING = "日よけ"
    GARAGE = "ガレージ"
    GATE = "門"
    DOOR = "ドア"
    WINDOW = "窓"
    LOCK = "鍵"
    TV = "テレビ"
    SPEAKER = "スピーカー"
    FAN = "扇風機"
    VENT = "換気扇"
    PURIFIER = "空気清浄機"
    HUMIDIFIER = "加湿器"
    DEHUMIDIFIER = "除湿機"
    HEATER = "ヒーター"
    BOILER = "給湯器"
    VACUUM = "掃除機"
    PLUG = "スイッチ"
    VALVE = "水やり"
    ALARM = "警備"
    SCENE = "シーン"
    BUTTON = "ボタン"
    # These only tell something.
    MOTION = "人の動き"
    LEAK = "水漏れ"
    SMOKE = "煙"
    MEASURE = "センサー"


# What else they are called, folded as `fold` does it. The longer word comes first where one begins like another.
WORDS: dict[Kind, tuple[str, ...]] = {
    Kind.LIGHT: ("電気", "電機", "照明", "らいと", "明かり", "灯り", "あかり", "電灯", "らんぷ", "電球"),
    Kind.CLIMATE: ("えあこん", "くーらー", "空調"),
    Kind.CURTAIN: ("かーてん",),
    Kind.BLIND: ("ぶらいんど", "ろーるすくりーん", "しぇーど"),
    Kind.SHUTTER: ("しゃったー", "雨戸"),
    Kind.AWNING: ("日よけ", "おーにんぐ"),
    Kind.GARAGE: (
        "がれーじ",
        "がれーじどあ",
        "がれーじしゃったー",
        "がれーじのどあ",
        "がれーじのしゃったー",
        "車庫",
        "車庫の扉",
    ),
    Kind.GATE: ("門扉", "門", "げーと"),
    Kind.DOOR: ("どあ", "扉"),
    Kind.WINDOW: ("窓",),
    Kind.LOCK: ("鍵", "かぎ", "錠", "すまーとろっく", "どあろっく", "どあの鍵"),
    Kind.TV: ("てれび", "tv"),
    Kind.SPEAKER: ("すぴーかー", "おーでぃお", "すてれお", "あんぷ", "音楽", "曲", "らじお"),
    Kind.FAN: ("扇風機", "さーきゅれーたー", "さーきゅれーた", "ふぁん"),
    Kind.VENT: ("換気扇",),
    Kind.PURIFIER: ("空気清浄機", "空気清浄器"),
    Kind.HUMIDIFIER: ("加湿器", "加湿機"),
    Kind.DEHUMIDIFIER: ("除湿機", "除湿器"),
    Kind.HEATER: ("ひーたー", "すとーぶ", "こたつ", "床暖房", "床暖", "ほっとかーぺっと"),
    Kind.BOILER: ("給湯器", "湯沸かし器"),
    Kind.VACUUM: ("掃除機", "お掃除ろぼっと", "掃除ろぼっと", "ろぼっと掃除機", "るんば"),
    Kind.PLUG: ("すいっち", "こんせんと", "ぷらぐ"),
    Kind.VALVE: ("水やり", "散水", "すぷりんくらー"),
    Kind.ALARM: ("警備", "せきゅりてぃ"),
    Kind.MOTION: ("人感せんさー", "人の動き"),
    Kind.LEAK: ("水漏れ",),
    Kind.SMOKE: ("煙", "火災"),
}


class Measure(StrEnum):
    """What a sensor tells. The value is the word for it."""

    TEMPERATURE = "温度"
    HUMIDITY = "湿度"
    CO2 = "二酸化炭素"
    PM25 = "PM2.5"
    BRIGHTNESS = "明るさ"
    POWER = "消費電力"
    ENERGY = "電力量"
    BATTERY = "電池"
    PRESSURE = "気圧"


MEASURES: dict[Measure, tuple[str, ...]] = {
    Measure.TEMPERATURE: ("温度", "室温", "気温"),
    Measure.HUMIDITY: ("湿度",),
    Measure.CO2: ("二酸化炭素", "二酸化炭素濃度", "二酸化炭素の濃度", "co2", "co2濃度", "co2の濃度"),
    Measure.PM25: ("pm2.5",),
    Measure.BRIGHTNESS: ("照度",),
    Measure.POWER: ("消費電力", "電力", "電気の使用量", "電気使用量"),
    Measure.ENERGY: ("電力量",),
    Measure.BATTERY: (
        "電池",
        "電池残量",
        "電池の残量",
        "電池の残り",
        "ばってりー",
        "ばってりー残量",
        "ばってりーの残量",
    ),
    Measure.PRESSURE: ("気圧",),
}

# By the classes of Home Assistant
_SENSORS = {
    "temperature": Measure.TEMPERATURE,
    "humidity": Measure.HUMIDITY,
    "carbon_dioxide": Measure.CO2,
    "pm25": Measure.PM25,
    "illuminance": Measure.BRIGHTNESS,
    "power": Measure.POWER,
    "energy": Measure.ENERGY,
    "battery": Measure.BATTERY,
    "atmospheric_pressure": Measure.PRESSURE,
    "pressure": Measure.PRESSURE,
}
_COVERS = {
    "curtain": Kind.CURTAIN,
    "blind": Kind.BLIND,
    "shade": Kind.BLIND,
    "shutter": Kind.SHUTTER,
    "awning": Kind.AWNING,
    "garage": Kind.GARAGE,
    "gate": Kind.GATE,
    "door": Kind.DOOR,
    "window": Kind.WINDOW,
}
_CONTACTS = {
    "door": Kind.DOOR,
    "opening": Kind.DOOR,
    "garage_door": Kind.GARAGE,
    "window": Kind.WINDOW,
    "lock": Kind.LOCK,
    "motion": Kind.MOTION,
    "occupancy": Kind.MOTION,
    "presence": Kind.MOTION,
    "moisture": Kind.LEAK,
    "smoke": Kind.SMOKE,
}
_DOMAINS = {
    "light": Kind.LIGHT,
    "climate": Kind.CLIMATE,
    "cover": Kind.CURTAIN,
    "lock": Kind.LOCK,
    "media_player": Kind.SPEAKER,
    "fan": Kind.FAN,
    "humidifier": Kind.HUMIDIFIER,
    "vacuum": Kind.VACUUM,
    "water_heater": Kind.BOILER,
    "switch": Kind.PLUG,
    "input_boolean": Kind.PLUG,
    "valve": Kind.VALVE,
    "alarm_control_panel": Kind.ALARM,
    "scene": Kind.SCENE,
    "script": Kind.SCENE,
    "button": Kind.BUTTON,
    "input_button": Kind.BUTTON,
}
# A plug or a button can be all sorts of things; often its name tells which.
_NAMED = (
    Kind.PURIFIER,
    Kind.HUMIDIFIER,
    Kind.DEHUMIDIFIER,
    Kind.HEATER,
    Kind.VENT,
    Kind.FAN,
    Kind.LIGHT,
    Kind.TV,
    Kind.CURTAIN,
    Kind.BLIND,
    Kind.SHUTTER,
    Kind.CLIMATE,
    Kind.SPEAKER,
)

# The same room under other names. The first one is what JARVIS says if the name of the room is not Japanese.
_ROOMS = (
    ("リビング", "リビングルーム", "居間", "living room", "living", "lounge"),
    ("寝室", "ベッドルーム", "bedroom"),
    ("キッチン", "台所", "kitchen"),
    ("ダイニング", "ダイニングルーム", "食堂", "dining room", "dining"),
    ("玄関", "エントランス", "entrance", "front door", "hallway entrance"),
    ("廊下", "通路", "hallway", "hall", "corridor"),
    ("子供部屋", "子ども部屋", "こども部屋", "kids room", "children's room", "nursery"),
    ("お風呂", "風呂", "浴室", "バスルーム", "風呂場", "bathroom", "bath"),
    ("洗面所", "洗面室", "脱衣所", "washroom"),
    ("トイレ", "お手洗い", "toilet"),
    ("書斎", "仕事部屋", "作業部屋", "オフィス", "study", "office"),
    ("和室", "tatami room"),
    ("ベランダ", "バルコニー", "balcony"),
    ("庭", "ガーデン", "garden", "backyard"),
    ("ガレージ", "車庫", "garage"),
    ("外", "屋外", "outside", "outdoor"),
)

_AWAY = ("unavailable", "unknown", "")


@dataclass(frozen=True)
class Place:
    """A room."""

    id: str
    name: str
    # Folded, with all the other names that it goes by
    names: tuple[str, ...]


@dataclass(eq=False)
class Thing:
    """Something at home that JARVIS may use, and how it is just now."""

    id: str
    kind: Kind
    name: str
    names: tuple[str, ...]
    place: Place | None = None
    measure: Measure | None = None
    state: str = ""
    about: Mapping[str, Any] = field(default_factory=dict)

    @property
    def domain(self) -> str:
        return self.id.partition(".")[0]

    @property
    def there(self) -> bool:
        """Whether it can be reached."""
        return self.state != "unavailable" and bool(self.state)

    @property
    def is_known(self) -> bool:
        """Whether it is known how it is just now."""
        return self.state not in _AWAY

    @property
    def spoken(self) -> str:
        """Its name together with the room, unless the name says that already."""
        if self.place is None or self.kind is Kind.SCENE:
            return self.name
        folded = fold(self.name)
        if any(folded.startswith(name) for name in self.place.names):
            return self.name
        return f"{self.place.name}の{self.name}"


@dataclass
class House:
    """All of it."""

    places: tuple[Place, ...] = ()
    things: dict[str, Thing] = field(default_factory=dict)

    def of(self, *kinds: Kind) -> list[Thing]:
        return [thing for thing in self.things.values() if thing.kind in kinds]


def fold(text: str) -> str:
    """One spelling for all: no spaces and quotes, small letters, and Hiragana for Katakana."""
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"[\s・_'’\"“”「」『』【】]+", "", text)
    return text.translate(_HIRAGANA)


_HIRAGANA = {code: code - 0x60 for code in range(ord("ァ"), ord("ヶ") + 1)}


def build(
    areas: Iterable[Mapping[str, Any]],
    devices: Iterable[Mapping[str, Any]],
    entities: Iterable[Mapping[str, Any]],
    states: Mapping[str, Mapping[str, Any]],
    allowed: Iterable[str],
) -> House:
    """Puts together what Home Assistant tells about the home. `allowed`: what JARVIS may use."""
    places = {area["area_id"]: _place(area) for area in areas}
    in_devices = {device["id"]: device for device in devices}
    known = {entity["entity_id"]: entity for entity in entities}
    things: dict[str, Thing] = {}
    for id in sorted(set(allowed) & states.keys()):
        about = states[id].get("attributes", {})
        entity = known.get(id, {})
        if entity.get("hidden_by") or entity.get("disabled_by"):
            continue
        device = in_devices.get(entity.get("device_id"), {})
        room = entity.get("area_id") or device.get("area_id")
        if thing := _thing(id, about, places.get(room), _names(about, entity, device)):
            thing.state = str(states[id].get("state", ""))
            things[id] = thing
    _find_rooms_by_name(things.values(), places)
    return House(tuple(places.values()), things)


def _place(area: Mapping[str, Any]) -> Place:
    name = str(area["name"])
    names = [fold(name), *(fold(alias) for alias in area.get("aliases") or ())]
    for room in _ROOMS:
        if folded := {fold(word) for word in room} & set(names):
            names += [fold(word) for word in room]
            if name.isascii() and folded:
                name = room[0]
    return Place(str(area["area_id"]), name, tuple(dict.fromkeys(names)))


def _names(about: Mapping[str, Any], entity: Mapping[str, Any], device: Mapping[str, Any]) -> list[str]:
    """All that it goes by. The first is what the user has named it, or else what Home Assistant calls it."""
    names = [entity.get("name"), about.get("friendly_name"), *(entity.get("aliases") or ())]
    if not entity.get("original_name"):
        # The device is nothing but this.
        names.append(device.get("name_by_user") or device.get("name"))
    return [str(name) for name in names if name]


def _thing(id: str, about: Mapping[str, Any], place: Place | None, names: list[str]) -> Thing | None:
    domain = id.partition(".")[0]
    sort = str(about.get("device_class") or "")
    name = names[0] if names else id
    measure = None
    if domain == "sensor":
        if (measure := _SENSORS.get(sort)) is None:
            return None
        kind = Kind.MEASURE
    elif domain == "binary_sensor":
        if (contact := _CONTACTS.get(sort)) is None:
            return None
        kind = contact
    elif domain in _DOMAINS:
        kind = _kind(domain, sort, fold(name))
    else:
        return None
    folded = [fold(each) for each in names or [id]]
    # 「リビング シーリングライト」 is 「シーリングライト」 to whoever is in that room.
    for each in tuple(folded):
        for room in place.names if place else ():
            rest = each.removeprefix(room).removeprefix("の")
            if each.startswith(room) and len(rest) > 1:
                folded.append(rest)
    return Thing(id, kind, name, tuple(dict.fromkeys(folded)), place, measure, about=about)


def _kind(domain: str, sort: str, name: str) -> Kind:
    if domain == "cover":
        return _COVERS.get(sort) or _by_name(name, _COVERS.values()) or Kind.CURTAIN
    if domain == "media_player":
        return Kind.TV if sort == "tv" or _by_name(name, (Kind.TV,)) else Kind.SPEAKER
    if domain == "humidifier" and sort == "dehumidifier":
        return Kind.DEHUMIDIFIER
    if domain in ("switch", "input_boolean", "fan"):
        return _by_name(name, _NAMED) or _DOMAINS[domain]
    return _DOMAINS[domain]


def _by_name(name: str, kinds: Iterable[Kind]) -> Kind | None:
    return next((kind for kind in kinds if any(_says(name, word) for word in WORDS[kind])), None)


def _says(name: str, word: str) -> bool:
    # 「電気ケトル」 and 「電気毛布」 are no lamps.
    return name.endswith(word) if word in ("電気", "電機") else word in name


def _find_rooms_by_name(things: Iterable[Thing], places: dict[str, Place]) -> None:
    """Whoever has not told Home Assistant where a thing is has often said so in its name."""
    for thing in things:
        # 「ガレージ」 may be the door itself.
        if thing.place or thing.kind is Kind.SCENE or thing.names[0] in WORDS.get(thing.kind, ()):
            continue
        rooms = [*places.values(), *(_place({"area_id": f"?{room[0]}", "name": room[0]}) for room in _ROOMS)]
        for room in rooms:
            for name in sorted(room.names, key=len, reverse=True):
                if thing.names[0].startswith(name):
                    thing.place = places.setdefault(room.id, room)
                    rest = thing.names[0].removeprefix(name).removeprefix("の")
                    if len(rest) > 1:
                        thing.names = (*thing.names, rest)
                    break
            if thing.place:
                break
