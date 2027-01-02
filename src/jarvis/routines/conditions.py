"""What has to happen first: 「玄関のドアが開いたら」, 「室温が28度を超えたら」, 「帰ってきたら」, 「Steamを開いたら」."""

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Protocol

from .. import days
from ..core.hands import CannotDo
from ..core.text import fold
from ..home.talk import number
from ..home.things import House, Kind, Measure, Thing
from ..home.words import Act, Wish, is_so
from .times import DURATION, lasts, length

# Below this a machine only waits, in watts; and it has to be so for so long until its work is over.
_AT_REST, _AT_WORK = 5.0, 10.0
_IS_OVER = 120.0
# What is 「っぱなし」, if nobody says how long
_LEFT_ALONE = 600.0
# Nobody is there if nobody has moved for so long.
_NOBODY_MOVES = 300.0
# What is too hot and too cold, if nobody says
_HOT, _COLD = 28.0, 18.0
# How far something that is measured has to come back until it can cross the line again
_BACK = {Measure.TEMPERATURE: 0.5, Measure.HUMIDITY: 3.0, Measure.CO2: 50.0, Measure.BATTERY: 5.0}


class World(Protocol):
    """All that can be waited for."""

    @property
    def house(self) -> House | None:
        """The things at home; None if they can't be seen just now."""

    def meant(self, question: str) -> Wish | None:
        """What a question about the home is about. Raises CannotDo if there is nothing like that."""

    def app(self, said: str) -> str:
        """What an app is called that the user means; empty if there is none."""

    def is_open(self, app: str) -> bool | None:
        """Whether an app has a window; None if nobody can tell. An empty name is a game in full screen."""

    @property
    def rains(self) -> bool | None:
        """Whether it rains where the user lives; None if nobody knows."""

    @property
    def hears_of_rain(self) -> bool:
        """Whether that is known sooner or later: the forecast may not be there yet."""


# Which of the things (or people, or apps) it is so for just now. What can't be seen is as it was before.
type Those = frozenset[str]
_IT: Those = frozenset(("it",))


@dataclass(frozen=True)
class Becomes:
    """Something at home goes on, off, open …"""

    things: tuple[str, ...]
    act: Act
    # For so many seconds it has to stay like that.
    lasting: float = 0.0

    def those(self, world: World, before: Those) -> Those:
        known = _known(world, self.things)
        if self.act in (Act.OFF, Act.CLOSE, Act.LOCK):
            # The light is off when the last lamp is.
            return _all_or_none(self.things, [bool(is_so(t, self.act)) for t in known], before)
        return _changed(before, {thing.id: bool(is_so(thing, self.act)) for thing in known})


@dataclass(frozen=True)
class Crosses:
    """Something that is measured at home gets above a line, or below it."""

    things: tuple[str, ...]
    measure: Measure
    line: float
    above: bool
    lasting: float = 0.0

    def those(self, world: World, before: Those) -> Those:
        now = {}
        for thing in _known(world, self.things):
            if (value := measured(thing, self.measure)) is not None:
                # What was over the line has to come back a little first, or it would cross it all the time.
                back = _BACK.get(self.measure, 0.0) if thing.id in before else 0.0
                now[thing.id] = value > self.line - back if self.above else value < self.line + back
        return _changed(before, now)


@dataclass(frozen=True)
class Rests:
    """A machine has done its work: it hardly takes any power any more."""

    things: tuple[str, ...]
    lasting: float = _IS_OVER

    def those(self, world: World, before: Those) -> Those:
        now = {}
        for meter in _known(world, self.things):
            if (power := measured(meter, Measure.POWER)) is not None:
                now[meter.id] = power < (_AT_WORK if meter.id in before else _AT_REST)
        return _changed(before, now)


@dataclass(frozen=True)
class Comes:
    """Somebody comes home, or the last one has left."""

    things: tuple[str, ...]
    home: bool
    lasting: float = 0.0

    def those(self, world: World, before: Those) -> Those:
        here = {person.id: person.state == "home" for person in _known(world, self.things)}
        if self.home:
            return _changed(before, here)
        return _all_or_none(self.things, [not there for there in here.values()], before)


@dataclass(frozen=True)
class Opens:
    """An app is opened, or closed. Without a name it is a game in full screen."""

    app: str
    now: bool
    lasting: float = 0.0

    def those(self, world: World, before: Those) -> Those:
        there = world.is_open(self.app)
        return before if there is None else _IT if there is self.now else frozenset()


@dataclass(frozen=True)
class Rains:
    """It begins to rain, or stops."""

    now: bool
    lasting: float = 0.0

    def those(self, world: World, before: Those) -> Those:
        rains = world.rains
        return before if rains is None else _IT if rains is self.now else frozenset()


@dataclass(frozen=True)
class Begins:
    """JARVIS has started, and with it mostly the computer."""

    lasting: float = 0.0

    def those(self, world: World, before: Those) -> Those:
        return before


type Condition = Becomes | Crosses | Rests | Comes | Opens | Rains | Begins


def all_of(condition: Condition) -> Those:
    """All the things it could be so for."""
    match condition:
        case Begins():
            return frozenset()
        case Opens() | Rains():
            return _IT
        case _:
            return frozenset(condition.things)


@dataclass(frozen=True)
class Hours:
    """From when until when on each day, in minutes after midnight."""

    begin: int
    end: int

    def hold(self, now: datetime) -> bool:
        at = now.hour * 60 + now.minute
        if self.begin <= self.end:
            return self.begin <= at < self.end
        return at >= self.begin or at < self.end

    @property
    def spoken(self) -> str:
        begin, end = (
            f"{at // 60 % 24}時{f'{at % 60}分' if at % 60 else ''}" for at in (self.begin, self.end)
        )
        return f"{begin}から{end}の間に"


@dataclass(frozen=True)
class Read:
    """A condition, how JARVIS calls it, and what stands behind it in the text."""

    condition: Condition
    # 「玄関のドアが開いたら」
    called: str
    rest: str
    # The user has said that it is to be done every time.
    always: bool
    # Only then it counts.
    hours: Hours | None = None


def _changed(before: Those, now: Mapping[str, bool]) -> Those:
    return frozenset(id for id in before | now.keys() if now.get(id, id in before))


def _all_or_none(things: tuple[str, ...], now: Sequence[bool], before: Those) -> Those:
    return before if not now else frozenset(things) if all(now) else frozenset()


def _known(world: World, ids: Sequence[str]) -> list[Thing]:
    """Those of the things that can be seen just now."""
    things = world.house.things if world.house else {}
    return [things[id] for id in ids if id in things and things[id].is_known]


def measured(thing: Thing, measure: Measure) -> float | None:
    keys = {Measure.TEMPERATURE: "current_temperature", Measure.HUMIDITY: "current_humidity"}
    value = thing.state if thing.kind is Kind.MEASURE else thing.about.get(keys.get(measure, ""))
    try:
        return float(value) if value is not None and thing.is_known else None
    except ValueError:
        return None


# How it is said

_ALWAYS = re.compile(
    r"(?:毎回|いつも|必ず|ずっと|毎度)(?:は|も|、)?|^(?:これから|今後|以後|今度から|次から)(?:ずっと)?(?:は|も|、)*"
)
_NEXT = re.compile(r"^(?:今度|次に|次|もし(?:も)?|もしも)(?:、)?")
# What ends a condition: 「開いたら」, 「開いたとき」, 「開くたびに」, 「開けっぱなしなら」
_IF = re.compile(
    r"(?:たら|だら|なら(?:ば)?|た(?:とき|時|場合)(?:は|に|には)?|る(?:とき|時)(?:は|に|には)?|(?P<each>(?:る|く|う|つ|す)(?:たび|度)に?|た(?:び|度)に))、?"
)

_BECOMES: tuple[tuple[Act, str, str], ...] = (
    # What it is, how the user says that it has happened, and how one would ask whether it is so
    (Act.ON, r"つい|付い|点い|つけ|付け|点け|つく?|点く?|入っ|入", "ついてる"),
    (Act.OFF, r"消え|消し|切れ|切っ|切|消す?", "消えてる"),
    (Act.OFF, r"止まっ|止ま|とまっ|終わっ|終わ|停止し", "止まってる"),
    (Act.ON, r"動い|動き出し|動き始め|動く?|始まっ|始ま", "動いてる"),
    (Act.OPEN, r"開い|あい|空い|開け|あけ|開く?|あく", "開いてる"),
    (Act.CLOSE, r"閉まっ|しまっ|閉め|しめ|閉じ|閉ま", "閉まってる"),
    (Act.LOCK, r"かかっ|かけ|かか|施錠され|施錠し", "かかってる"),
)
_LASTING = r"っ?(?:ぱなし|放し)(?:だっ|に(?:なっ|し))?(?:てい?)?|(?:て|で)い?|たまま(?:だっ|に(?:なっ|し))?"
_CALLED = {
    "ついてる": "ついたら",
    "消えてる": "消えたら",
    "止まってる": "止まったら",
    "動いてる": "動いたら",
    "開いてる": "開いたら",
    "閉まってる": "閉まったら",
    "かかってる": "かかったら",
}
_FOR_LONG = re.compile(rf"{DURATION}(?:以上|も|くらい|ぐらい)?(?:、)?")

_MEASURE = re.compile(
    r"(?P<what>.*?(?:温度|室温|気温|湿度|濃度|二酸化炭素|co2|pm2\.5|照度|電力|電池|残量|ばってりー))(?:が|は|も)?"
    rf"(?P<number>{days.NUMBER})(?P<half>度半|半)?(?:度|℃|%|ぱーせんと|ppm|わっと|w|るくす)?"
    r"(?P<how>を?超え|以上(?:に(?:なっ|な)?)?(?:だっ)?|を?上回っ|より(?:も)?(?:高く|上)(?:がっ|に?なっ)?|まで上がっ"
    r"|を?下回っ|以下(?:に(?:なっ|な)?)?(?:だっ)?|未満(?:に(?:なっ|な)?)?(?:だっ)?|を?切っ|より(?:も)?(?:低く|下)(?:がっ|に?なっ)?|まで下がっ|に(?:なっ|達し))"
)
_DOWN = re.compile(r"下|未満|切|低く")
_FEELS = re.compile(
    r"(?P<where>.*?)(?:が|は)?(?P<how>暑く|あつく|寒く|さむく|乾燥し|じめじめし)(?:なっ(?:てき)?|てき|すぎ)?"
)

_PERSON = re.compile(
    r"(?:(?P<who>.+?)(?:が|は|も)|(?P<all>みんな|全員|誰も|だれも))?(?:家に|うちに|家へ|自宅に)?"
    r"(?:(?P<comes>帰ってき|帰っ|帰宅し|着い|戻ってき|戻っ|帰)|(?P<leaves>(?:家を|うちを)?(?:出かけ|でかけ|外出し|出)|留守にし|留守に(?:なっ|な)|いなくなっ))"
)
_EVERYBODY = re.compile(r"誰も|だれも|みんな|全員|家族全員|家族みんな")
_ANYBODY = re.compile(r"(?:私|わたし|僕|ぼく|俺|おれ|自分|誰か|だれか|家族|家族の誰か)")
_MOTION = re.compile(
    r"(?:(?P<where>.+?)(?:に|で|の|を))?(?:(?:人|誰か|だれか|誰|だれ)(?:が|を|の動きが|の動きを)|人感せんさーが|動きが)"
    r"(?:来|き|通っ|動い|いた?|検知し|入っ|入ってき|近づい|反応し|あっ|見つけ)"
)
_LEAK = re.compile(r"(?:(?P<where>.+?)(?:に|で|の))?水漏れ(?:が|を)?(?:し|あっ|検知し|起き|見つかっ)")
_SMOKE = re.compile(
    r"(?:(?P<where>.+?)(?:に|で|の|から))?(?:煙|火災|火事)(?:が|を)?(?:出|し|あっ|検知し|起き|に?なっ)"
)
_GAS = re.compile(
    r"(?:(?P<where>.+?)(?:に|で|の|から))?(?:がす(?:漏れ)?|一酸化炭素)(?:が|を)?(?:漏れ|出|し|あっ|検知し|起き|に?なっ)"
)
_NOBODY = re.compile(
    rf"(?:(?P<where>.+?)(?:に|から|で|の))?(?:{DURATION})?(?:人|誰|だれ)(?:も|が)(?:いなくなっ|いなかっ|動かなかっ)"
)
_RAIN = re.compile(
    r"(?:外で|外の)?(?:雨|雪)が(?:(?P<falls>降っ(?:てき)?|ふっ(?:てき)?|降りだし|降り出し)|止ん|やん|あがっ|上がっ)"
)
_COMPUTER = re.compile(
    r"(?:ぱそこん|pc|じゃーびす|jarvis)(?:を|が)?(?:つけ|つい|起動し|立ち上げ|立ち上がっ|始まっ)"
)
_APP = re.compile(
    r"(?P<app>.+?)(?:を|が)(?:(?P<opens>開い|起動し|立ち上げ|立ち上がっ|始め|始まっ|開|起動す)|(?P<closes>閉じ|終了し|終わっ|やめ|終わらせ))"
)


_CLOCK = rf"({days.NUMBER})時(半)?"
_HOURS = re.compile(
    rf"^(?:{_CLOCK}(?:から|〜|～){_CLOCK}(?:まで)?(?:の間)?|(?P<part>早朝|夜中|真夜中|深夜|夜間|夜|朝|昼間|日中|昼))(?:に|は|で|だけ|、)*(?=.{{3}})"
)
_PARTS = {
    "早朝": Hours(4 * 60, 7 * 60),
    "朝": Hours(5 * 60, 10 * 60),
    **dict.fromkeys(("昼間", "日中", "昼"), Hours(9 * 60, 17 * 60)),
    **dict.fromkeys(("夜間", "夜"), Hours(18 * 60, 5 * 60)),
    **dict.fromkeys(("夜中", "真夜中", "深夜"), Hours(22 * 60, 5 * 60)),
}


def read(text: str, world: World) -> Read | None:
    """The condition at the beginning of a sentence. `text` is tidy.

    Raises CannotDo if it is one, but there is nothing here that could tell when it comes true.
    """
    always = bool(_ALWAYS.search(text))
    text = _NEXT.sub("", _ALWAYS.sub("", text))
    hours = None
    if within := _HOURS.match(text):
        text = text[within.end() :]
        hours = _hours(within)
    for end in _IF.finditer(text):
        said, rest = text[: end.start()], text[end.end() :]
        if said and rest and (found := _read(said, world)):
            condition, called = found
            return Read(condition, called, rest, always or end["each"] is not None, hours)
    return None


def _hours(said: re.Match[str]) -> Hours:
    if part := said["part"]:
        return _PARTS[part]
    begin, end = (
        round(days.number(hour)) % 24 * 60 + (30 if half else 0)
        for hour, half in ((said[1], said[2]), (said[3], said[4]))
    )
    return Hours(begin, end)


def _read(said: str, world: World) -> tuple[Condition, str] | None:
    folded = fold(said)
    if _COMPUTER.fullmatch(folded):
        return Begins(), "JARVIS が起動したら"
    if rain := _RAIN.fullmatch(folded):
        if not world.hears_of_rain:
            raise CannotDo("設定の「全般」で「天気の場所」を選ぶと、雨が降ったかどうかが分かります。")
        falls = bool(rain["falls"])
        return Rains(falls), "雨が降ってきたら" if falls else "雨がやんだら"
    for reader in (_measure, _feeling, _nobody, _somebody, _danger, _person, _state, _app):
        if found := reader(said, folded, world):
            return found
    return None


def _measure(said: str, folded: str, world: World) -> tuple[Condition, str] | None:
    if not (found := _MEASURE.fullmatch(folded)):
        return None
    line = days.number(found["number"]) + (0.5 if found["half"] else 0)
    return _crossing(found["what"], line, not _DOWN.search(found["how"]), world)


def _feeling(said: str, folded: str, world: World) -> tuple[Condition, str] | None:
    if not (found := _FEELS.fullmatch(folded)):
        return None
    where, how = found["where"], found["how"]
    if where in ("外", "そと"):
        return None
    room = "" if where in ("", "部屋") else f"{where}の"
    if how in ("乾燥し", "じめじめし"):
        dry = how == "乾燥し"
        return _crossing(f"{room}湿度", 40.0 if dry else 65.0, not dry, world)
    hot = how in ("暑く", "あつく")
    return _crossing(f"{room}温度", _HOT if hot else _COLD, hot, world)


def _crossing(what: str, line: float, above: bool, world: World) -> tuple[Condition, str] | None:
    wish = world.meant(f"{what}は?")
    if wish is None or not isinstance(wish.about, Measure):
        return None
    ids = tuple(thing.id for thing in wish.things)
    unit = _UNITS.get(wish.about, "")
    places = {thing.place.name for thing in wish.things if thing.place}
    where = f"{places.pop()}の" if len(places) == 1 else ""
    called = f"{where}{wish.about.value}が{number(line)}{unit}を{'超え' if above else '下回っ'}たら"
    return Crosses(ids, wish.about, line, above), called


_UNITS = {
    Measure.TEMPERATURE: "度",
    Measure.HUMIDITY: "%",
    Measure.CO2: "ppm",
    Measure.BATTERY: "%",
    Measure.POWER: "W",
    Measure.BRIGHTNESS: "ルクス",
}


def _somebody(said: str, folded: str, world: World) -> tuple[Condition, str] | None:
    """Somebody moves in a room."""
    if not (found := _MOTION.fullmatch(folded)):
        return None
    return _noticed(Kind.MOTION, found["where"] or "", "人が来たら", "人の動きを知るセンサー", world)


def _nobody(said: str, folded: str, world: World) -> tuple[Condition, str] | None:
    """Nobody is in a room any more, as far as its sensor can tell."""
    if not (found := _NOBODY.fullmatch(folded)):
        return None
    where = found["where"] or ""
    if not where and world.house and not world.house.of(Kind.MOTION):
        # Then the whole home is meant.
        return None
    long = lasts(found.groupdict()) or _NOBODY_MOVES
    begins, called = _noticed(Kind.MOTION, where, "", "人の動きを知るセンサー", world)
    return replace(begins, act=Act.OFF, lasting=long), f"{called}{length(long)}間、人の動きがなかったら"


def _danger(said: str, folded: str, world: World) -> tuple[Condition, str] | None:
    if found := _LEAK.fullmatch(folded):
        return _noticed(Kind.LEAK, found["where"] or "", "水漏れがあったら", "水漏れのセンサー", world)
    if found := _SMOKE.fullmatch(folded):
        return _noticed(Kind.SMOKE, found["where"] or "", "煙を検知したら", "煙のセンサー", world)
    if found := _GAS.fullmatch(folded):
        return _noticed(Kind.GAS, found["where"] or "", "ガスを検知したら", "ガスのセンサー", world)
    return None


def _noticed(kind: Kind, where: str, called: str, what: str, world: World) -> tuple[Becomes, str]:
    house = world.house
    there = house.of(kind) if house else []
    if where:
        there = [thing for thing in there if where in _all_names(thing)]
    if not there:
        raise CannotDo(f"{f'{where}に、' if where else ''}{what}がつながっていません。")
    place = there[0].place.name if where and there[0].place else ""
    particle = "に" if kind is Kind.MOTION else "で"
    return Becomes(
        tuple(thing.id for thing in there), Act.ON
    ), f"{f'{place}{particle}' if place else ''}{called}"


def _all_names(thing: Thing) -> tuple[str, ...]:
    return (*thing.names, *(thing.place.names if thing.place else ()))


def _person(said: str, folded: str, world: World) -> tuple[Condition, str] | None:
    if not (found := _PERSON.fullmatch(folded)):
        return None
    who, comes = found["who"] or "", bool(found["comes"])
    people = world.house.of(Kind.PERSON) if world.house else []
    named = [person for person in people if who and any(who in name for name in person.names)]
    if who and not named and not (_ANYBODY.fullmatch(who) or _EVERYBODY.fullmatch(who)):
        return None
    if not people:
        raise CannotDo(
            "家にいるかどうかが分からないので、できません。"
            "Home Assistant で「人」にスマートフォンを結び付けて、「家電をつなぐ」で選ぶと、できるようになります。"
        )
    ids = tuple(person.id for person in named or people)
    subject = f"{named[0].name}が" if named else ""
    if comes:
        return Comes(ids, True), f"{subject}帰ってきたら"
    return Comes(ids, False), f"{subject or ('' if len(people) == 1 else 'みんな')}出かけたら"


def _state(said: str, folded: str, world: World) -> tuple[Condition, str] | None:
    """「玄関のドアが開い」, 「玄関のドアが10分開きっぱなし」"""
    for act, verbs, question in _BECOMES:
        found = re.fullmatch(rf"(?P<what>.+?)(?:が|を|は|も)?(?:{verbs})(?P<lasting>{_LASTING})?", folded)
        if not found:
            # 「開きっぱなし」 and 「つきっぱなし」
            found = re.fullmatch(
                rf"(?P<what>.+?)(?:が|を|は|も)?(?:{_STEMS.get(question, '-')})(?P<lasting>{_LASTING})",
                folded,
            )
        if not found:
            continue
        what = found["what"]
        lasting = _LEFT_ALONE if re.search("ぱなし|放し|まま", found["lasting"] or "") else 0.0
        if long := _FOR_LONG.search(what):
            what = (what[: long.start()] + what[long.end() :]).strip("、がをはもに")
            lasting = lasts(long.groupdict())
        elif found["lasting"] and not lasting:
            # 「電気がついていたら消して」 is to be done now.
            return None
        what = re.sub(r"[がをはもに、]+$", "", what)
        if act is Act.OFF and question == "止まってる" and (machine := _machine(what, world)):
            return Rests((machine.id,)), f"{_name_of(machine)}が止まったら"
        wish = world.meant(f"{what}は{question}?")
        if wish is None or not isinstance(wish.about, Act):
            continue
        things = [thing for thing in wish.things if thing.kind is not Kind.LOCK] or list(wish.things)
        ids = tuple(thing.id for thing in things)
        called = f"{wish.called}が{_CALLED[question]}"
        if lasting:
            called = f"{wish.called}が{length(lasting)}{question.removesuffix('る')}いたら"
        return Becomes(ids, wish.about, lasting), called
    return None


_STEMS = {"開いてる": "開き|あき", "ついてる": "つき|付き|点き"}


def _machine(what: str, world: World) -> Thing | None:
    """Whatever tells how much power a machine takes: a washing machine never says when it is done."""
    meters = [t for t in (world.house.of(Kind.MEASURE) if world.house else ()) if t.measure is Measure.POWER]
    return next((t for t in meters if len(what) > 1 and any(name.startswith(what) for name in t.names)), None)


def _name_of(meter: Thing) -> str:
    return (
        re.sub(r"[\s　]*の?(?:現在の)?(?:消費)?(?:電力|パワー|power)$", "", meter.name, flags=re.I)
        or meter.name
    )


def _app(said: str, folded: str, world: World) -> tuple[Condition, str] | None:
    if not (found := _APP.fullmatch(folded)):
        return None
    opens = bool(found["opens"])
    if re.fullmatch(r"(?:何か)?げーむ", found["app"]):
        return Opens("", opens), "ゲームを始めたら" if opens else "ゲームを終えたら"
    if name := world.app(said[: found.end("app")]):
        return Opens(name, opens), f"{name}を{'開い' if opens else '閉じ'}たら"
    return None


# What is told when it has come true

_PAST = {
    "ついたら": "つきました",
    "消えたら": "消えました",
    "止まったら": "止まりました",
    "動いたら": "動きました",
    "開いたら": "開きました",
    "閉まったら": "閉まりました",
    "かかったら": "かかりました",
    "いたら": "います",
    "超えたら": "超えました",
    "下回ったら": "下回りました",
    "なかったら": "ありませんでした",
    "来たら": "来ました",
    "あったら": "ありました",
    "検知したら": "検知しました",
    "帰ってきたら": "帰ってきました",
    "出かけたら": "出かけました",
    "やんだら": "やみました",
    "降ってきたら": "降ってきました",
    "始めたら": "始まりました",
    "終えたら": "終わりました",
    "閉じたら": "閉じました",
    "起動したら": "起動しました",
}


def happened(condition: Condition, called: str, those: Collection[str], world: World) -> str:
    """「玄関のドアが開いたら」 → 「玄関のドアが開きました。」 `those`: for which of the things it has come true."""
    what = called.replace("ゲームを", "ゲームが")
    if isinstance(condition, Opens) and condition.app:
        what = f"{condition.app}が{'開いたら' if condition.now else '閉じたら'}"
    things = world.house.things if world.house else {}
    found = [things[id] for id in those if id in things]
    several = not isinstance(condition, Begins | Opens | Rains) and len(condition.things) > 1
    if several and len(found) == 1 and "が" in what:
        # 「窓が開いたら」: which one it was
        what = f"{found[0].spoken}が{what.partition('が')[2]}"
    ending = next((end for end in sorted(_PAST, key=len, reverse=True) if what.endswith(end)), "")
    said = f"{what.removesuffix(ending)}{_PAST[ending]}。" if ending else f"{what.removesuffix('ら')}。"
    value = measured(found[0], condition.measure) if isinstance(condition, Crosses) and found else None
    if isinstance(condition, Crosses) and len(found) == 1 and value is not None:
        said += f"今は{number(value)}{_UNITS.get(condition.measure, '')}です。"
    return said


# How it is kept


def to_data(condition: Condition) -> dict[str, Any]:
    match condition:
        case Becomes(things, act, lasting):
            return {"becomes": act.value, "things": list(things), "lasting": lasting}
        case Crosses(things, measure, line, above, lasting):
            told = {"crosses": measure.value, "things": list(things), "line": line}
            return {**told, "above": above, "lasting": lasting}
        case Rests(things, lasting):
            return {"rests": True, "things": list(things), "lasting": lasting}
        case Comes(things, home, _):
            return {"comes": home, "things": list(things)}
        case Opens(app, now, _):
            return {"opens": now, "app": app}
        case Rains(now, _):
            return {"rains": now}
        case Begins():
            return {"begins": True}


def from_data(data: Mapping[str, Any]) -> Condition:
    """Raises KeyError, TypeError or ValueError if it is none."""
    if "becomes" in data:
        return Becomes(tuple(data["things"]), Act(data["becomes"]), float(data["lasting"]))
    if "crosses" in data:
        what = Measure(data["crosses"])
        return Crosses(
            tuple(data["things"]), what, float(data["line"]), bool(data["above"]), float(data["lasting"])
        )
    if "rests" in data:
        return Rests(tuple(data["things"]), float(data["lasting"]))
    if "comes" in data:
        return Comes(tuple(data["things"]), bool(data["comes"]))
    if "rains" in data:
        return Rains(bool(data["rains"]))
    if "opens" in data:
        return Opens(str(data["app"]), bool(data["opens"]))
    if "begins" in data:
        return Begins()
    raise ValueError(f"no condition: {data}")
