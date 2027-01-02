"""What JARVIS says about what it is to do later."""

import re
from collections.abc import Sequence
from datetime import datetime

from .. import days, verbs
from . import times
from .conditions import Hours
from .rules import Kind, Rule
from .times import Every, Interval, Once, Sun, length

NAMES = {Kind.TIMER: "タイマー", Kind.ALARM: "アラーム", Kind.REMINDER: "お知らせ", Kind.TASK: "予約"}

_ONLY_ONCE = "一度だけです。毎回なら「毎回」と言ってください。"
# What wants an answer, and not something to be done
_TO_ANSWER = re.compile(
    r"(?:教え|調べ|聞かせ|話し|見せ|読ん|読み上げ|言っ|伝え|知らせ|報告し|まとめ|要約し)[てで]\w*$|か$|は$|[?？]$"
)


def when(rule: Rule, now: datetime) -> str:
    """「明日の7時」, 「平日の7時」, 「玄関のドアが開いたら」"""
    if isinstance(rule.when, Once | Every | Interval | Sun):
        return times.spoken(rule.when, now)
    hours = _hours(rule.hours)
    later = f"{length(rule.after)}後に、" if rule.after else ""
    return f"{hours}{rule.called}{f'、{later}'.removesuffix('、') if later else ''}"


def promise(rule: Rule, now: datetime) -> str:
    """What is said when it has been set."""
    at = when(rule, now)
    if rule.kind is Kind.TIMER:
        long = length(rule.when.after) if isinstance(rule.when, Once) else at
        about = f"「{rule.text}」のタイマーを、{long}で" if rule.text else f"{long}のタイマーを"
        return f"{about}始めました。"
    timed = not rule.waits_for_something
    # 「毎日7時に」, 「30分ごとに」, and 「ドアが開いたら、」
    at = f"{at}に" if timed else at
    match rule.kind:
        case Kind.ALARM:
            said = f"{at}、{f'「{rule.text}」の' if rule.text else ''}アラームを鳴らします。"
        case Kind.REMINDER if not rule.text:
            said = f"{at}{'' if timed else '、'}お知らせします。"
        case Kind.REMINDER:
            said = f"{at}、「{rule.text.rstrip('。')}」とお知らせします。"
        case _:
            said = f"{at}、{_what_is_done(rule)}"
    return said if timed or rule.always else said + _ONLY_ONCE


def _what_is_done(rule: Rule) -> str:
    if rule.deed and not _TO_ANSWER.search(rule.text):
        return f"{verbs.polite(rule.deed)}。"
    return f"「{rule.text}」に{'お答えします' if _TO_ANSWER.search(rule.text) else '取りかかります'}。"


def _hours(hours: Hours | None) -> str:
    return f"{hours.spoken}、" if hours else ""


def called(rule: Rule, now: datetime, *, this_time: bool = False) -> str:
    """What it is called in a list: 「明日の7時のアラーム」, 「玄関のドアが開いたら電気をつける」.

    `this_time`: only the next one is meant, and not all that come after it.
    """
    at = when(rule, now)
    if this_time and rule.due:
        at = f"{days.called(rule.due.date(), now.date())}の{days.clock(rule.due)}"
    # With a full stop it is what is said then word for word.
    text = f"「{rule.text.removesuffix('。')}」" if rule.text else ""
    what = rule.deed or text
    if rule.kind is Kind.TIMER:
        long = f"{length(rule.when.after)}の" if isinstance(rule.when, Once) and rule.when.after else ""
        return f"{f'{text}の' if text else long}タイマー"
    if rule.waits_for_something:
        about = f"{text}と" if text else ""
        return f"{at}、{f'{about}お知らせ' if rule.kind is Kind.REMINDER else what}"
    if isinstance(rule.when, Once) and rule.when.after:
        at = f"{days.called(rule.when.at.date(), now.date())}の{days.clock(rule.when.at)}"
    match rule.kind:
        case Kind.TASK:
            return f"{at}に{what}"
        case _:
            return f"{at}の{f'{text}の' if text else ''}{NAMES[rule.kind]}"


def setting(rule: Rule, now: datetime) -> str:
    """What it is called to set this, for the record."""
    what = called(rule, now)
    by_itself = rule.kind is Kind.TASK or rule.waits_for_something
    return f"予約する（{what}）" if by_itself else f"{what}をセットする"


def told(rules: Sequence[Rule], now: datetime, name: str = "予約") -> str:
    """What there is, for somebody who asks."""
    if not rules:
        return f"{name}は、ありません。"
    if all(rule.kind is Kind.TIMER for rule in rules):
        return left(rules, now)
    if len(rules) == 1:
        return f"{called(rules[0], now)}があります。"
    some = "、".join(called(rule, now) for rule in rules[:_MOST_SAID])
    more = f"、ほかに{len(rules) - _MOST_SAID}件" if len(rules) > _MOST_SAID else ""
    return f"{len(rules)}件あります。{some}{more}です。"


_MOST_SAID = 5


def left(rules: Sequence[Rule], now: datetime) -> str:
    """「あと3分です。」"""
    said = []
    for rule in rules:
        seconds = max(0.0, (rule.due - now).total_seconds()) if rule.due else 0.0
        # Nobody wants to hear the seconds of an hour.
        seconds = 60 * round(seconds / 60) if seconds > 600 else seconds
        about = f"{called(rule, now)}は、" if rule.text or len(rules) > 1 else ""
        said.append(f"{about}あと{length(seconds)}です。")
    return "".join(said)


def sentence(text: str) -> str:
    """What is told at the time of a reminder: 「薬を飲む」 → 「薬を飲む時間です。」"""
    if text.endswith(("。", "！", "？", "!", "?")):
        # The user has said word for word what they want to hear.
        return text
    if text.endswith(("ない", "ません")):
        return f"{text}でください。" if text.endswith("ない") else f"{text}。"
    if text.endswith(("て", "で")):
        return f"{text}ください。"
    if verbs.is_verb(text):
        # 「荷物が届く」 happens by itself; 「薬を飲む」 somebody has to do.
        return f"{verbs.polite(text)}。" if _HAPPENS.search(text) else f"{text}時間です。"
    if text.endswith(("日", "です", "ます", "よ", "ね", "だ", "時間")):
        return f"{text.removesuffix('だ')}{'です' if text.endswith(('日', 'だ', '時間')) else ''}。"
    return f"{text}の時間です。"


_HAPPENS = re.compile(r"[^、]が[^をに]*$")


def at_its_time(rule: Rule, now: datetime, happened: str = "") -> str:
    """What is said when it is time. `happened`: what it has waited for."""
    if rule.kind is Kind.TIMER:
        long = length(rule.when.after) if isinstance(rule.when, Once) else ""
        about = f"「{rule.text}」のタイマーです。" if rule.text else ""
        return f"{about}{f'{long}経ちました。' if long else ''}" or "時間です。"
    if rule.waits_for_something:
        return happened + (sentence(rule.text) if rule.text else "")
    if rule.kind is Kind.ALARM:
        at = (
            f"{'おはようございます。' if 4 <= now.hour < 11 and not rule.text else ''}{days.clock(now)}です。"
        )
        return at + (sentence(rule.text) if rule.text else "")
    if rule.text:
        return sentence(rule.text)
    if isinstance(rule.when, Once) and rule.when.after:
        return f"{length(rule.when.after)}経ちました。"
    if isinstance(rule.when, Interval):
        return f"{length(rule.when.seconds)}経ちました。"
    return f"{days.clock(now)}になりました。"


def missed(rules: Sequence[Rule]) -> str:
    """What is told about what should have been while JARVIS did not run."""
    some = "、".join(
        f"{days.clock(rule.due)}の{f'「{rule.text}」' if rule.text else NAMES[rule.kind]}"
        for rule in rules
        if rule.due
    )
    return f"JARVIS が動いていない間に、時間が過ぎました: {some}"
