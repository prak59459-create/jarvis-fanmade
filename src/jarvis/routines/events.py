"""What is going to be, if somebody tells that when they want to be reminded: 「10時から会議があるから、10分前に教えて」."""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .. import days, verbs
from . import times
from .times import CLOCK, DURATION, PART, NoSuchTime, Once, lasts

_DAY = re.compile(
    rf"(?P<named>今夜|今晩|今朝|明朝|明晩|{days.WORD}|{days.WEEKDAY}|{days.DATE})(?:の?{PART})?(?P<joins>[はがものに、]*)"
)
# 「毎週水曜は」
_DAYS = re.compile(rf"(?P<named>毎日|毎朝|毎晩|平日|週末|毎週の?{days.WEEKDAY})(?P<joins>[はがものに、]*)")
_ITS_WEEKDAY = re.compile(rf"(?:その)?{days.WEEKDAY}の?")
# 「30分後に出かける」, 「あと30分で出る」
_SOON = re.compile(rf"(?:今から|あと)?{DURATION}(?:後|くらい|ぐらい)*(?:に|で|、)")
_HOUR = re.compile(rf"(?:{PART}の?)?{CLOCK}")
# The wish begins with a time of day, and the day was said before it.
_BY_THE_CLOCK = re.compile(rf"、*(?:{PART}|{CLOCK})")
_HAS_A_TIME = re.compile(
    rf"{days.WORD}|{days.WEEKDAY}|{days.DATE}|{DURATION}|今夜|今晩|明朝|明晩|毎|平日|週末|たら|とき|時に"
)
# 「前の日の夜に」, 「当日の朝に」, 「3日前に」
_THE_DAY_BEFORE = re.compile(
    rf"(?:その)?(?:(?P<same>当日|その日)|前日|前の日|前(?=の?[晩夜])|(?P<days>{days.NUMBER})日前|(?P<weeks>{days.NUMBER})週間前)の?"
)
_BEFORE = re.compile(rf"(?:その)?{DURATION}前(?:くらい|ぐらい|ごろ|頃)?(?=に|、)")
_A_PLAN = re.compile(
    r"(?P<plan>.+?)の?(?:予定)?(?:が(?:ある|あります|始まる|始まります|入ってる|入っている)|に行く|だ|な|です)"
)

# What the user has to do: 「出すの忘れそう」, 「出さないといけない」, 「出したい」
_FORGETS = re.compile(
    r"(?P<what>.*?)(?P<it>の|こと)?(?:を|は)?(?:すぐ|よく|つい|いつも|うっかり|また|絶対に?|たぶん|多分|きっと)*"
    r"忘れ(?:そう|がち|やすい|る|ちゃう|ちゃいそう|てしまう|てしまいそう)(?:だ|な|です)?"
)
_MUST = re.compile(
    r"(?P<not>.+?)な(?:いと|きゃ|くちゃ|ければ|くては)(?:いけない|いけません|だめ|ダメ|駄目|ならない|なりません|まずい)?(?:だ|な|です)?"
)
_WANTS_TO = re.compile(r"(?P<stem>.+?)(?:(?<!み)|(?<=[飲読頼休込組積進済編]み))たい(?:です)?")
_IS = re.compile(r"(?P<noun>.+?)(?:だ|な|です)")
# What goes on already, and what somebody does as soon as they have said it
_NOW = re.compile(
    r"^(?:今から|いまから|これから|今|もう|ちょっと|少し|そろそろ)"
    r"|(?:[っいしんえけげせねべめれき]|来|見|出|寝|着)[てで]い?る$|(?:寝|眠|休|横にな)[るむ]$"
)
# How somebody feels is nothing to be told of later.
_FEELS = re.compile(
    r"(?:心配|不安|苦手|大変|面倒|暇|ひま|だめ|ダメ|駄目|大事|好き|嫌い|下手|元気|楽しみ|ギリギリ|ぎりぎり)$"
)
# 「荷物が届く」 happens by itself.
HAPPENS = re.compile(r"[^、]が[^をに]*$")


@dataclass(frozen=True)
class Event:
    # As it was said, but for the day at the beginning
    what: str
    # That day, or 「毎日」 if it is so every day
    day: str = ""
    # What stands behind the day: 「は」, 「が」, 「の」
    joins: str = ""
    on: date | None = None
    # If the hour was said as well
    at: datetime | None = None

    def place(self, wish: str) -> str:
        """The wish with a time that does not count from this any more. Nothing if it is not known when this is."""
        if found := _BEFORE.match(wish):
            if self.at is None:
                plan = _A_PLAN.fullmatch(self.what)
                return f"{plan['plan']}の{wish}" if plan else ""
            at = self.at - timedelta(seconds=lasts(found.groupdict()))
            return f"{at.month}月{at.day}日の{at.hour}時{at.minute}分{wish[found.end() :]}"
        if found := _THE_DAY_BEFORE.match(wish):
            if self.on is None:
                return ""
            ahead = 0 if found["same"] else round(days.number(found["days"] or "0")) or 1
            if found["weeks"]:
                ahead = 7 * round(days.number(found["weeks"]))
            day, rest = self.on - timedelta(days=ahead), wish[found.end() :]
            return f"{day.month}月{day.day}日{'' if rest.startswith('に') else 'の'}{rest}"
        if self.day.startswith("毎週"):
            wish = _ITS_WEEKDAY.sub("", wish, count=1)
        if not self.day or (_HAS_A_TIME.search(wish) and not _BY_THE_CLOCK.match(wish)):
            return wish
        return f"{self.day}{'の' if _BY_THE_CLOCK.match(wish) else '、'}{wish}"

    def duty(self, today: date | None) -> str:
        """What the user has to do, to be reminded of today. Nothing if they don't say that they have to."""
        if found := _FORGETS.fullmatch(self.what):
            what = found["what"].rstrip("を、")
            if what and not found["it"] and not what.endswith(("が", "も")) and _IS_STEM.search(what):
                # 「消し忘れる」
                what = verbs.from_polite(what)
            return (
                self._on_another_day(what, today)
                if not what or verbs.is_verb(what)
                else f"{what}を忘れないでください。"
            )
        if found := _MUST.fullmatch(self.what):
            return self._on_another_day(verbs.from_not(found["not"]), today)
        if found := _WANTS_TO.fullmatch(self.what):
            return self._on_another_day(verbs.from_polite(found["stem"]), today)
        return ""

    def told(self, today: date | None, *, later: bool = False) -> str:
        """What there is to tell of it today. Nothing if it is only why somebody wants something now.

        `later`: it was said for what comes, and not as the reason.
        """
        if (duty := self.duty(today)) or _FORGETS.fullmatch(self.what):
            return duty
        what = self.what
        if what.endswith("ます"):
            return f"{self._when(today)}{what}。"
        if verbs.is_verb(what):
            return self._on_another_day(what, today) if later or not _NOW.search(what) else ""
        found = _IS.fullmatch(what)
        if found is None or _FEELS.search(found["noun"]) or (not later and _NOW.search(what)):
            return ""
        return f"{self._when(today)}{found['noun']}です。"

    def _when(self, today: date | None) -> str:
        """The day, as it is called then. Nothing if it has come."""
        if not self.day or self.on is None or today is None or self.on == today:
            return ""
        joins = "の" if _HOUR.match(self.what) else self.joins if self.joins in ("は", "が") else "、"
        return f"{days.called(self.on, today)}{joins}"

    def _on_another_day(self, what: str, today: date | None) -> str:
        when = self._when(today)
        if not when or not what:
            return what
        return f"{when}{verbs.polite(what)}。" if HAPPENS.search(what) else f"{when}{what}予定です。"


_IS_STEM = re.compile(r"[一-龯][いきぎしちにびみりえけげせてねべめれ]$")


def read(said: str, now: datetime) -> Event:
    """`said` is tidy: 「明日は9時から会議だ」"""
    said = re.sub(r"(?:の|ん)(?:だ|です)$", "", said)
    if found := _DAYS.match(said):
        return Event(said[found.end() :], found["named"], found["joins"])
    if found := _SOON.match(said):
        soon = now + timedelta(seconds=lasts(found.groupdict()))
        return Event(said[found.end() :], on=soon.date(), at=soon)
    found = _DAY.search(said)
    if found is None:
        return Event(said, at=_at(said, "", now))
    day = f"{found['named']}の{found['part']}" if found["part"] else found["named"]
    what = said[found.end() :]
    on, at = _date(day, now), _at(what, day, now)
    if found.start():
        # 「締め切りは20日だ」
        return Event(said, on=on, at=at)
    return Event(what, day, found["joins"], on, at)


def _date(day: str, now: datetime) -> date | None:
    try:
        found = times.find(f"{day}に", now)
    except NoSuchTime:
        return None
    # 「今日」 alone is no time.
    return found.time.at.date() if found and isinstance(found.time, Once) else now.date()


def _at(what: str, day: str, now: datetime) -> datetime | None:
    hour = _HOUR.search(what)
    if hour is None:
        return None
    try:
        found = times.find(f"{day}{'の' if day else ''}{hour[0]}に", now)
    except NoSuchTime:
        return None
    return found.time.at if found and isinstance(found.time, Once) else None
