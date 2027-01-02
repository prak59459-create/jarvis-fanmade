"""When something is to be done: 「10分後」, 「明日の朝7時」, 「平日の7時半」, 「30分ごと」, 「日の入りの10分前」."""

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .. import days, sun
from ..days import NUMBER

# Nothing is done more often than this.
_SHORTEST = 60.0
_EVERY_DAY = frozenset(range(7))
_WORKDAYS = frozenset(range(5))
_WEEKEND = frozenset((5, 6))


class NoSuchTime(Exception):
    """The time is over, or there is none like that. The message says so."""


@dataclass(frozen=True)
class Once:
    at: datetime
    # Seconds from now, if that is how the user has put it.
    after: float = 0.0

    def next(self, now: datetime) -> datetime | None:
        return self.at if self.at > now else None


@dataclass(frozen=True)
class Every:
    """At the same time again and again."""

    hour: int
    minute: int = 0
    # Monday is 0.
    weekdays: frozenset[int] = _EVERY_DAY
    # Once a month on this day; in a month that is too short, on its last.
    day: int = 0

    def next(self, now: datetime) -> datetime | None:
        at = now.replace(hour=self.hour, minute=self.minute, second=0, microsecond=0)
        for ahead in range(63):
            then = at + timedelta(days=ahead)
            if then > now and self._is_on(then):
                return then
        return None

    def _is_on(self, then: datetime) -> bool:
        if not self.day:
            return then.weekday() in self.weekdays
        last = (days.next_month(then.date()) - timedelta(days=1)).day
        return then.day == min(self.day, last)


@dataclass(frozen=True)
class Interval:
    """Every so many seconds."""

    seconds: float

    def next(self, now: datetime) -> datetime | None:
        return now + timedelta(seconds=self.seconds)


@dataclass(frozen=True)
class Sun:
    """When it rises or sets."""

    rises: bool
    latitude: float
    longitude: float
    # So many seconds later; earlier if it is below zero
    shift: float = 0.0
    daily: bool = False

    def next(self, now: datetime) -> datetime | None:
        passes = sun.rises if self.rises else sun.sets
        # Far in the north there are days without.
        for ahead in range(-1, 366):
            at = passes(now.date() + timedelta(days=ahead), self.latitude, self.longitude)
            if at and (then := at.replace(second=0, microsecond=0) + timedelta(seconds=self.shift)) > now:
                return then
        return None


type Time = Once | Every | Interval | Sun


@dataclass(frozen=True)
class Found:
    """A time, and where in the text it stands."""

    time: Time
    begin: int
    end: int
    # Only a day was named, or a part of it, and JARVIS has chosen the hour.
    vague: bool = False
    # The hour may stand apart from the day.
    apart: tuple[int, int] = (0, 0)

    def without(self, text: str, gap: str = "") -> str:
        """What is said besides the time. `gap`: what is put where it was."""
        begin, end = self.apart
        behind = text[self.end : begin] + gap + text[end:] if end else text[self.end :]
        return text[: self.begin] + gap + behind


# How it is said

_DURATION = (
    rf"(?:(?P<hours>{NUMBER})時間(?P<half_hour>半)?(?:と|、)?)?(?:(?P<minutes>{NUMBER})分(?P<half_minute>半)?(?:と|、)?)?"
    rf"(?:(?P<seconds>{NUMBER})秒)?"
)
_SOME = rf"(?=(?:{NUMBER})(?:時間|分|秒))"
DURATION = _SOME + _DURATION
_LONGER = rf"(?P<count>{NUMBER})(?P<unit>日|週間)後"
CLOCK = (
    rf"(?:(?P<hour>{NUMBER})時(?!間|停止|的|代|期)(?:(?P<half>半)|(?P<minute>{NUMBER})分)?(?:の?(?P<before>{NUMBER})分前)?"
    r"|(?<!\d)(?P<digits>\d{1,2}):(?P<digits2>\d{2})(?!\d)|(?P<noon>正午|お昼ちょうど|零時))"
)
PART = r"(?P<part>早朝|明け方|朝方?|午前中?|お昼|昼間?|午後|夕方|夜中|深夜|未明|夜|晩|am|pm|AM|PM)"
_NIGHTS = r"(?P<tonight>今夜|今晩|今朝|明朝|明日の?朝|明晩|翌朝)"
_JOINS = r"(?:の|は|、|に)?"
_DAY = rf"(?:{_LONGER}|{days.DATE}|{_NIGHTS}|{days.WORD}|{days.WEEKDAY})"
_DIGIT = "[一二三四五六七八九十]"
_OFTEN = (
    r"(?P<often>毎日|毎朝|毎晩|毎夜|毎夕|平日|週末|毎週末|土日|休日)"
    r"|(?:毎週|いつも)の?(?P<weekly>[月火水木金土日](?:曜日?)?(?:(?:と|、|・|か)?[月火水木金土日](?:曜日?)?)*)"
    r"|(?P<weekly2>[月火水木金土日](?:曜日?)?(?:(?:と|、|・)[月火水木金土日](?:曜日?)?)+"
    rf"|(?<![今明毎本先\d])(?<!{_DIGIT})[月火水木金土日]{{2,6}}(?:曜日?)?(?=の|は|、|朝|昼|夜|\d|{_DIGIT}))"
    rf"|毎月の?(?P<monthly>{NUMBER})日"
)
# What follows shows that it is the time at which something is to be done, and not what it is about:
# 「7時に教えて」, but not 「7時の電車」, 「7時から」 or 「7時までに」.
_AT = r"(?:ちょうど|きっかり|ごろ|頃|くらい|ぐらい)?(?:に?なったら|になると|に(?!は?(?:する|なる))|、|,|で(?=[^はも])|$|は(?=.*(?:て|で)))"
_RELATIVE = re.compile(
    rf"(?:今から|いまから|これから|あと|後)?(?:{DURATION}(?:後|あと|経っ(?:たら|て)|たっ?(?:たら|て)|し(?:たら|て)から?|したら|で(?=教え|知らせ|呼ん|起こし))|{_LONGER})"
    r"(?:くらい|ぐらい|ごろ|頃)?(?:に|、|で(?=[^はも])|(?![のはがまもと以]))"
)
_ABSOLUTE = re.compile(rf"(?:{_DAY}{_JOINS})?(?:{PART}{_JOINS})?(?:{CLOCK})?{_AT}")
_REPEATED = re.compile(rf"(?:{_OFTEN}){_JOINS}(?:{PART}{_JOINS})?(?:{CLOCK})?{_AT}?")
_INTERVAL = re.compile(
    rf"(?:{DURATION}|(?P<hourly>毎時|1時間|一時間))(?:ごと|毎|おき)に?、?|(?P<each>毎時)(?:に|、)?"
)

_SUN = re.compile(
    r"(?P<daily>毎日|毎朝|毎晩|毎夕|毎夜|いつも)?[の、]?(?:明日の?|今日の?)?"
    r"(?:(?P<up>日の出|夜明け|日が(?:昇っ|のぼっ|出)たら|明るくなったら)"
    r"|(?P<down>日の入り?|日没|日暮れ|日が(?:沈んだ|しずんだ|暮れた|落ちた)ら|暗くなったら))(?:の|から)?"
    rf"(?:{DURATION}(?P<way>前|後)|後)?"
    # 「日の出町の天気」 and 「夜明け前のあらすじ」 are something else.
    r"(?:(?<=[ら後前])(?![のはもがを])|(?:と同時|ちょうど|ごろ|頃|くらい|ぐらい)*(?:に?なったら|に|、|で|$))、?"
)

# What is meant by a part of the day alone
_USUAL = {
    **dict.fromkeys(("早朝", "明け方", "未明"), 5),
    **dict.fromkeys(("朝", "朝方", "今朝", "明朝", "明日朝", "翌朝"), 7),
    **dict.fromkeys(("午前", "午前中"), 10),
    **dict.fromkeys(("昼", "昼間", "お昼"), 12),
    "午後": 15,
    "夕方": 17,
    **dict.fromkeys(("夜", "晩", "今夜", "今晩", "明晩"), 21),
    **dict.fromkeys(("夜中", "深夜"), 24),
}
_MORNING = 8
_NAP = timedelta(hours=3)
_OFTEN_PARTS = {"毎朝": "朝", "毎晩": "夜", "毎夜": "夜", "毎夕": "夕方"}
_OFTEN_DAYS = {"平日": _WORKDAYS, **dict.fromkeys(("週末", "毎週末", "土日", "休日"), _WEEKEND)}
_LATER_PARTS = {"今夜": (0, "夜"), "今晩": (0, "夜"), "明晩": (1, "夜"), "今朝": (0, "朝")}


def tidy(text: str) -> str:
    """The text as it is read here: without spaces, and with one form for each letter."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).rstrip("。、.!?")


def find(
    text: str, now: datetime, *, wakes: bool = False, here: tuple[float, float] | None = None
) -> Found | None:
    """The time at which something is to be done.

    `text` is tidy; `wakes`: somebody is to be woken; `here`: latitude and longitude, if they are known.
    Raises NoSuchTime if there is one, but it is over.
    """
    if (found := _SUN.search(text)) and (found["up"] or found["down"]):
        if here is None:
            raise NoSuchTime("設定の「全般」で「天気の場所」を選ぶと、日の出と日の入りの時刻が分かります。")
        shift = lasts(found.groupdict()) * (-1 if found["way"] == "前" else 1)
        return Found(Sun(bool(found["up"]), *here, shift, bool(found["daily"])), found.start(), found.end())
    for pattern, read in (
        (_INTERVAL, _interval),
        (_RELATIVE, _relative),
        (_REPEATED, _repeated),
        (_ABSOLUTE, _absolute),
    ):
        for found in pattern.finditer(text):
            said = found.groupdict()
            # Who is to be woken in three days wants to be asked when.
            vague = _clock(said) is None if "noon" in said else wakes and bool(said.get("count"))
            if not found[0].strip("に、,はで") or (vague and found[0].endswith("は")):
                # 「明日は晴れるか教えて」 is to be answered now.
                continue
            if time := read(said, now, wakes):
                return Found(time, found.start(), found.end(), vague)
    return None


def lasts(said: Mapping[str, str | None]) -> float:
    """How many seconds DURATION has found."""

    def count(name: str, half: str = "") -> float:
        whole = days.number(said[name] or "0")
        return whole + 0.5 if half and said[half] else whole

    return 3600 * count("hours", "half_hour") + 60 * count("minutes", "half_minute") + count("seconds")


def _interval(said: Mapping[str, str | None], now: datetime, wakes: bool) -> Time | None:
    seconds = 3600.0 if said["hourly"] or said["each"] else lasts(said)
    if seconds < _SHORTEST:
        raise NoSuchTime("1分より短い間隔では、できません。")
    return Interval(seconds)


def _relative(said: Mapping[str, str | None], now: datetime, wakes: bool) -> Time | None:
    if said["count"]:
        ahead = timedelta(days=days.number(said["count"]) * (7 if said["unit"] == "週間" else 1))
        return Once(now + ahead, ahead.total_seconds())
    seconds = lasts(said)
    return Once(now + timedelta(seconds=seconds), seconds) if seconds else None


def _repeated(said: Mapping[str, str | None], now: datetime, wakes: bool) -> Time | None:
    often = said["often"] or ""
    part = said["part"] or _OFTEN_PARTS.get(often, "")
    clock = _clock(said)
    if clock is None:
        hour, minute = _USUAL.get(part, _MORNING), 0
    else:
        hour, minute = _on_the_day(clock[0], part, wakes), clock[1]
    if said["monthly"]:
        return Every(hour % 24, minute, day=round(days.number(said["monthly"])))
    weekdays = _OFTEN_DAYS.get(often, _EVERY_DAY)
    if named := said["weekly"] or said["weekly2"]:
        weekdays = frozenset(days.WEEKDAYS.index(day) for day in re.sub(r"曜日?|[と、・か]", "", named))
    if hour >= 24:
        # 「金曜の深夜0時」 is the Saturday already.
        weekdays = frozenset((day + 1) % 7 for day in weekdays)
    return Every(hour % 24, minute, weekdays)


def _absolute(said: Mapping[str, str | None], now: datetime, wakes: bool) -> Time | None:
    today = now.date()
    part, day = said["part"] or "", None
    if soon := said["tonight"]:
        ahead, part = _LATER_PARTS.get(soon, (1, "朝"))
        day = today + timedelta(days=ahead)
    elif said["count"]:
        day = today + timedelta(days=days.number(said["count"]) * (7 if said["unit"] == "週間" else 1))
    elif said["word"] or said["weekday"] or said["day"]:
        day = days.named(said, today)
        if day is None:
            raise NoSuchTime("その日付はありません。")
    if said["noon"] == "正午":
        part = "昼"
    clock = _clock(said)
    if clock is None:
        if not part and (day is None or day == today):
            return None
        hour, minute = _USUAL.get(part, _MORNING), 0
    elif day is None and not part:
        return Once(_soonest(*clock, now, wakes))
    elif day == today and not part:
        at = _soonest(*clock, now, wakes)
        return _still_ahead(at if at.date() == today or clock[0] == 24 else now, now)
    else:
        hour, minute = _on_the_day(clock[0], part, wakes), clock[1]
    if day is None:
        # 「夜9時に」 said at ten at night is tomorrow's.
        at = _at(now, hour, minute)
        if hour >= 24 and (early := at - timedelta(days=1)) > now:
            at = early
        return Once(at if at > now else at + timedelta(days=1))
    at = _at(datetime.combine(day, now.time()), hour, minute)
    if at <= now and said["weekday"] and not said["after"]:
        # 「水曜の朝7時に」 on a Wednesday afternoon
        at += timedelta(days=7)
    return _still_ahead(at, now)


def _still_ahead(at: datetime, now: datetime) -> Once:
    if at <= now:
        raise NoSuchTime("その時刻は、もう過ぎています。")
    return Once(at)


def _at(day: datetime, hour: int, minute: int) -> datetime:
    """24 is midnight at the end of the day."""
    return day.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(hours=hour, minutes=minute)


def _clock(said: Mapping[str, str | None]) -> tuple[int, int] | None:
    if noon := said["noon"]:
        return (24 if noon == "零時" else 12), 0
    if said["digits"]:
        hour, minute = int(said["digits"]), int(said["digits2"] or 0)
    elif said["hour"]:
        hour = round(days.number(said["hour"]))
        minute = 30 if said["half"] else round(days.number(said["minute"] or "0"))
        if said["before"]:
            whole = hour * 60 + minute - round(days.number(said["before"]))
            hour, minute = divmod(whole, 60)
    else:
        return None
    if hour > 30 or minute > 59 or hour < 0:
        raise NoSuchTime("その時刻はありません。")
    return hour, minute


def _on_the_day(hour: int, part: str, wakes: bool) -> int:
    """The hour as it is counted from the beginning of that day."""
    if hour > 12:
        return hour
    match part:
        case "午後" | "pm" | "PM":
            return hour + 12 if hour < 12 else 12
        case "早朝" | "明け方" | "朝" | "朝方" | "午前" | "午前中" | "am" | "AM":
            return hour % 12 if part.lower() == "am" else hour
        case "昼" | "昼間" | "お昼" | "夕方":
            return hour + 12 if hour < 8 else hour
        case "夜" | "晩":
            # 「夜の2時」 is two hours after midnight.
            return hour + 12 if 5 <= hour <= 12 else hour + 24
        case "夜中" | "深夜":
            return hour + 12 if 9 <= hour <= 12 else hour + 24
        case "未明":
            return hour
        case _:
            # Whoever says 「明日の3時」 is hardly up at three in the morning.
            return hour + 12 if 1 <= hour <= 5 and not wakes else hour


def _soonest(hour: int, minute: int, now: datetime, wakes: bool) -> datetime:
    """The next time that a clock on the wall shows this."""
    if hour > 24:
        return _at(now, hour, minute)
    hours = (hour,) if hour > 12 or hour == 0 else (hour, hour + 12)
    ahead = sorted(_at(now, each + 24 * day, minute) for day in range(-1, 3) for each in hours)
    ahead = [at for at in ahead if at > now]
    if wakes and 4 <= hour <= 11 and not (now.hour < 16 and ahead[0] - now < _NAP):
        return next(at for at in ahead if at.hour == hour)
    if hour < 5 and len(hours) > 1 and 5 <= now.hour < 20:
        # By day nobody thinks of three o'clock at night.
        return next(at for at in ahead if at.hour > 12)
    return ahead[0]


# How JARVIS says it


def spoken(time: Time, now: datetime) -> str:
    """「10分後」, 「明日の7時」, 「平日の7時30分」, 「1時間ごと」"""
    match time:
        case Once(at, after):
            if after and after < 24 * 3600:
                return f"{length(after)}後"
            if at.hour == 0 and (at.date() - now.date()).days == 1:
                return f"今夜の{days.clock(at)}"
            return f"{days.called(at.date(), now.date())}の{days.clock(at)}"
        case Every(hour, minute, weekdays, day):
            clock = f"{hour}時{f'{minute}分' if minute else ''}"
            if day:
                return f"毎月{day}日の{clock}"
            if weekdays == _EVERY_DAY:
                return f"毎日{clock}"
            if weekdays in (_WORKDAYS, _WEEKEND):
                return f"{'平日' if weekdays == _WORKDAYS else '土日'}の{clock}"
            return f"毎週{'と'.join(f'{days.WEEKDAYS[each]}曜日' for each in sorted(weekdays))}の{clock}"
        case Interval(seconds):
            return f"{length(seconds)}ごと"
        case Sun(rises, _, _, shift, daily):
            called = "日の出" if rises else "日の入り"
            if shift:
                called += f"の{length(abs(shift))}{'後' if shift > 0 else '前'}"
            following = time.next(now)
            if daily or following is None:
                return f"毎日、{called}"
            return f"{days.called(following.date(), now.date())}の{called}、{days.clock(following)}"


def length(seconds: float) -> str:
    """「3分」, 「1時間30分」, 「90秒」"""
    whole = round(seconds)
    if whole < 60 or (whole < 120 and whole % 60):
        return f"{whole}秒"
    hours, rest = divmod(whole, 3600)
    minutes, left = divmod(rest, 60)
    parts = ((hours, "時間"), (minutes, "分"), (left, "秒"))
    return "".join(f"{count}{unit}" for count, unit in parts if count)


# How it is kept


def to_data(time: Time) -> dict[str, Any]:
    match time:
        case Once(at, after):
            return {"at": at.isoformat(), "after": after}
        case Every(hour, minute, weekdays, day):
            return {"hour": hour, "minute": minute, "weekdays": sorted(weekdays), "day": day}
        case Interval(seconds):
            return {"seconds": seconds}
        case Sun(rises, latitude, longitude, shift, daily):
            return {"sun": rises, "here": [latitude, longitude], "shift": shift, "daily": daily}


def from_data(data: Mapping[str, Any]) -> Time:
    """Raises KeyError, TypeError or ValueError if it is none."""
    if "sun" in data:
        latitude, longitude = map(float, data["here"])
        return Sun(bool(data["sun"]), latitude, longitude, float(data["shift"]), bool(data["daily"]))
    if "at" in data:
        return Once(datetime.fromisoformat(data["at"]), float(data["after"]))
    if "hour" in data:
        return Every(
            int(data["hour"]), int(data["minute"]), frozenset(map(int, data["weekdays"])), int(data["day"])
        )
    return Interval(float(data["seconds"]))
