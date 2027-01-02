"""Days and times in Japanese, as they are said and heard: 「明後日」, 「来週の火曜日」, 「1月15日」, 「7時半」."""

import re
from collections.abc import Mapping
from contextlib import suppress
from datetime import date, datetime, timedelta

WEEKDAYS = "月火水木金土日"
WEEKS = {"今週": 0, "来週": 1, "再来週": 2}
# How many days from today
DAY_WORDS = {
    "今日": 0,
    "きょう": 0,
    "本日": 0,
    "明日": 1,
    "あした": 1,
    "あす": 1,
    "明後日": 2,
    "あさって": 2,
    "明々後日": 3,
    "しあさって": 3,
}

_DIGITS = {letter: value for value, letter in enumerate("〇一二三四五六七八九")}
# The recogniser writes numbers in either way.
NUMBER = r"(?:\d+(?:\.\d+)?|[〇一二三四五六七八九十百]+)"
_N = r"(?:\d{1,2}|[一二三四五六七八九十]{1,3})"

# 「29日目」, 「3日間」 and 「三日おき」 count days, and 「二日酔い」, 「三日月」 and 「四日市」 are words of their own.
_NO_DATE = (
    "目|間|前|後|分|以内|以上|以下|ごと|毎|おき|ぶり|連続|ずつ|中(?!に)|かけて?|がかり|坊主|酔|月|市|町"
)
DATE = (
    rf"(?:(?:(?P<month>{_N})月|(?P<next_month>来月)の?|(?P<this_month>今月)の?)?(?P<day>{_N})日(?!{_NO_DATE}))"
    r"(?:\((?:[月火水木金土日])\))?"
)
# 「明日香さん」 and 「今日子さん」 are people.
WORD = rf"(?P<word>{'|'.join(sorted(DAY_WORDS, key=len, reverse=True))})(?!香|葉|子(?!供|ども))"
WEEKDAY = r"(?P<after>今週|来週|再来週|次|今度)?の?(?P<weekday>[月火水木金土日])曜日?"


def number(text: str) -> float:
    """「12」, 「十二」, 「百二十」 and 「1.5」"""
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text)
    total, digit = 0, 0
    for letter in text:
        if letter in "十百":
            total += (digit or 1) * (10 if letter == "十" else 100)
            digit = 0
        else:
            digit = digit * 10 + _DIGITS[letter]
    return float(total + digit)


def named(said: Mapping[str, str | None], today: date) -> date | None:
    """The day that DATE, WORD or WEEKDAY has found; None if there is no such day."""
    if word := said["word"]:
        return today + timedelta(days=DAY_WORDS[word])
    if weekday := said["weekday"]:
        after = said["after"] or ""
        monday = today - timedelta(days=today.weekday())
        day = monday + timedelta(days=WEEKDAYS.index(weekday) + 7 * WEEKS.get(after, 0))
        return day + timedelta(days=7) if day < today and after not in WEEKS else day
    return _dated(said, today) if said["day"] else None


def _dated(said: Mapping[str, str | None], today: date) -> date | None:
    day = round(number(said["day"] or ""))
    try:
        if said["month"]:
            found = date(today.year, round(number(said["month"])), day)
            return found if found >= today - timedelta(days=60) else found.replace(year=today.year + 1)
        if said["next_month"]:
            return next_month(today).replace(day=day)
        if said["this_month"]:
            return today.replace(day=day)
    except ValueError:
        return None
    return _next(day, today)


def _next(day: int, today: date) -> date | None:
    """「31日」 said in February is in March."""
    month = today
    for _ in range(3):
        with suppress(ValueError):
            if (found := month.replace(day=day)) >= today:
                return found
        month = next_month(month)
    return None


def next_month(day: date) -> date:
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1)


def called(day: date, today: date | None) -> str:
    """The day as it is said: 「明日」, 「金曜日」, 「1月15日 金曜日」."""
    ahead = (day - today).days if today else -1
    if 0 <= ahead <= 2:
        return ("今日", "明日", "明後日")[ahead]
    weekday = f"{WEEKDAYS[day.weekday()]}曜日"
    return weekday if 0 <= ahead < 7 else f"{day.month}月{day.day}日{'' if today else ' '}{weekday}"


def clock(at: datetime) -> str:
    return f"{at.hour}時{f'{at.minute}分' if at.minute else ''}"
