"""What is to be done later, as plain data for the screens: the window, and the iPad."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from . import talk
from .rules import Kind, Rule
from .times import Once

NOTHING: dict[str, Any] = {"rules": []}


def shown(rules: Sequence[Rule], now: datetime) -> dict[str, Any]:
    """All of it, what comes first first.

    Nothing in it says 「明日」 or how long there is left, because that changes
    while the same data stands on the screen.
    """
    return {"rules": [_shown(rule, now) for rule in rules]}


def _shown(rule: Rule, now: datetime) -> dict[str, Any]:
    once = rule.when if isinstance(rule.when, Once) else None
    when = "" if once else talk.when(rule, now)
    if rule.waits_for_something and rule.always:
        when += "（毎回）"
    return {
        "id": rule.id,
        "kind": rule.kind.value,
        "what": _what(rule),
        "when": when,
        # Seconds since 1970; None if something has to happen first
        "due": rule.due.timestamp() if rule.due else None,
        # How long it takes in all, if it is a timer
        "length": once.after if once and rule.kind is Kind.TIMER else 0.0,
        "active": rule.active,
        # Whether it can be told to do nothing for a while. What comes only once is either wanted or not.
        "pauses": rule.repeats or rule.waits_for_something,
    }


def _what(rule: Rule) -> str:
    if rule.kind is Kind.TASK:
        return rule.deed or rule.text
    # With a full stop it is what is said then word for word.
    return rule.text.removesuffix("。") or talk.NAMES[rule.kind]
