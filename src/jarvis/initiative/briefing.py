"""What JARVIS tells in the morning and at night, and when somebody wants to know how things are."""

from collections.abc import Sequence
from datetime import datetime, timedelta

from .. import days, weather
from ..agenda import Appointment
from ..routines import talk
from ..routines.rules import Kind, Rule
from .checks import Seen
from .hints import Hint

# Somebody who sleeps until then need not be told.
_NEXT_MORNING = timedelta(hours=18)
_EARLY = 11
# So many things that are not as they should be are told. The rest is only counted.
_MOST_TOLD = 4


def greeting(name: str) -> str:
    return f"おはようございます、{name}。" if name else "おはようございます。"


def morning(seen: Seen) -> str:
    """The day that lies ahead."""
    now = seen.now
    said = f"今日は{now.month}月{now.day}日、{days.WEEKDAYS[now.weekday()]}曜日です。"
    if seen.weather:
        said += weather.brief(seen.weather, "今日")
    return said if seen.plans is None else said + _day(seen.plans, now)


def _day(plans: Sequence[Appointment], now: datetime) -> str:
    today = [one for one in plans if one.is_on(now.date(), now.date()) and (one.whole_day or one.ends > now)]
    whole = [one for one in today if one.whole_day]
    timed = [one for one in today if not one.whole_day]
    said = f"今日は、{'と'.join(f'「{one.title}」' for one in whole[:3])}の日です。" if whole else ""
    if not timed:
        return said or "今日の予定はありません。"
    first = timed[0]
    begun = first.begins <= now
    about = f"今は「{first.title}」" if begun else f"{days.clock(first.begins)}からの「{first.title}」"
    if len(timed) == 1:
        return f"{said}予定は、{about}です。"
    return f"{said}予定は{len(timed)}件で、最初は{about}です。"


def night(seen: Seen, rules: Sequence[Rule], doors: Sequence[Hint]) -> str:
    """What is still open, and when the user is to get up. Empty if there is nothing to say about the night."""
    now = seen.now
    said = "".join(hint.text for hint in doors)
    alarm = next((rule for rule in rules if rule.kind is Kind.ALARM and rule.active and rule.due), None)
    if alarm and alarm.due and alarm.due - now < _NEXT_MORNING:
        return f"{said}{days.called(alarm.due.date(), now.date())}は、{days.clock(alarm.due)}に起こします。"
    first = next((one for one in seen.plans or () if not one.whole_day and one.begins > now), None)
    if first and first.begins - now < _NEXT_MORNING and first.begins.hour < _EARLY:
        when = f"{days.called(first.begins.date(), now.date())}は、{days.clock(first.begins)}から"
        return f"{said}{when}「{first.title}」です。アラームは、セットされていません。"
    return said


def report(seen: Seen, hints: Sequence[Hint], rules: Sequence[Rule], work: str) -> str:
    """How everything is. `work`: what JARVIS has to do just now, in a sentence."""
    now = seen.now
    said = "".join(hint.plainly or hint.text for hint in hints[:_MOST_TOLD])
    if more := len(hints) - _MOST_TOLD:
        said += f"ほかに{more}件あります。" if more > 0 else ""
    said = said or "特に問題はありません。"
    said += work
    if seen.weather:
        said += f"外は{seen.weather.words}、{seen.weather.temperature:.0f}度です。"
    if plan := next((one for one in seen.plans or () if not one.whole_day and one.begins > now), None):
        day = days.called(plan.begins.date(), now.date())
        said += f"次の予定は、{day}の{days.clock(plan.begins)}からの「{plan.title}」です。"
    if rule := next((one for one in rules if one.active and one.due), None):
        said += f"次の予約は、{talk.called(rule, now, this_time=True)}です。"
    return said
