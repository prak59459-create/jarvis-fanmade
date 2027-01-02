"""What JARVIS is to do later, and how that is kept: timers, alarms, reminders, and whatever waits for its time."""

import json
import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from typing import Any

from ..store import Store
from . import conditions, times
from .conditions import Condition, Hours
from .times import Every, Interval, Once, Sun, Time

log = logging.getLogger(__name__)


class Kind(StrEnum):
    TIMER = "timer"
    ALARM = "alarm"
    # The user is told something.
    REMINDER = "reminder"
    # Something is done, or a question answered.
    TASK = "task"


@dataclass(frozen=True)
class Rule:
    """Something that is to be done at its time, or when something has happened."""

    kind: Kind
    when: Time | Condition
    # 「パスタ」 of a timer, 「薬を飲む」 of a reminder, 「電気を消して」 of a task
    text: str = ""
    # What has to happen: 「玄関のドアが開いたら」. What a time is called changes from day to day.
    called: str = ""
    # Every time that it happens, and not only once
    always: bool = False
    # Only what happens at these hours counts.
    hours: Hours | None = None
    # It is done so many seconds after it has happened.
    after: float = 0.0
    # What is done is called so; empty if the expert has to see to it.
    deed: str = ""
    # The user was asked beforehand and has said yes.
    agreed: bool = False
    # Nothing if something has to happen first
    due: datetime | None = None
    active: bool = True
    # What the user has said
    asked: str = ""
    made: datetime = field(default_factory=datetime.now)
    last: datetime | None = None
    # For which of the things it was so when JARVIS looked last
    so: frozenset[str] = frozenset()
    id: int = 0

    @property
    def repeats(self) -> bool:
        match self.when:
            case Every() | Interval():
                return True
            case Once():
                return False
            case Sun(daily=daily):
                return daily
            case _:
                return self.always

    @property
    def condition(self) -> Condition | None:
        """What has to happen first, if no clock tells when."""
        return None if isinstance(self.when, Once | Every | Interval | Sun) else self.when

    @property
    def waits_for_something(self) -> bool:
        return self.condition is not None

    @property
    def length(self) -> float:
        """How long it takes, if it was set for so many seconds."""
        match self.when:
            case Once(after=after):
                return after
            case Interval(seconds):
                return seconds
        return 0.0

    def next(self, now: datetime) -> datetime | None:
        """When it is due; None if something has to happen first."""
        return self.when.next(now) if isinstance(self.when, Once | Every | Interval | Sun) else None


class Rules:
    """All of them, on the disk and in memory."""

    def __init__(self, store: Store, changed: Callable[[], None] = lambda: None) -> None:
        self._store = store
        self._changed = changed
        self._rules: dict[int, Rule] = {}
        for row in store.execute("SELECT * FROM rules ORDER BY id"):
            try:
                self._rules[row["id"]] = _from_row(row)
            except (KeyError, TypeError, ValueError) as error:
                log.warning("rule %d can't be read: %r", row["id"], error)

    @property
    def all(self) -> list[Rule]:
        """What comes first stands first; then what waits for something."""
        return sorted(self._rules.values(), key=lambda rule: (rule.due or datetime.max, rule.id))

    def get(self, id: int) -> Rule | None:
        return self._rules.get(id)

    def add(self, rule: Rule) -> Rule:
        """Keeps another one. One that was dropped gets its old number back."""
        what = json.dumps(_what(rule), ensure_ascii=False)
        with self._store:
            made = self._store.execute(
                "INSERT INTO rules (id, asked, kind, what, due, active, made, last) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (rule.id or None, rule.asked, rule.kind, what, *_row(rule)),
            )
        rule = replace(rule, id=int(made.lastrowid or 0))
        self._rules[rule.id] = rule
        self._changed()
        return rule

    def put(self, rule: Rule) -> None:
        """Keeps it as it is now. What was dropped meanwhile stays away."""
        if rule.id not in self._rules:
            return
        self._rules[rule.id] = rule
        what = json.dumps(_what(rule), ensure_ascii=False)
        with self._store.beside():
            self._store.execute(
                "UPDATE rules SET asked = ?, kind = ?, what = ?, due = ?, active = ?, made = ?, last = ? WHERE id = ?",
                (rule.asked, rule.kind, what, *_row(rule), rule.id),
            )
        self._changed()

    def drop(self, id: int) -> Rule | None:
        rule = self._rules.pop(id, None)
        if rule:
            with self._store.beside():
                self._store.execute("DELETE FROM rules WHERE id = ?", (id,))
            self._changed()
        return rule


def _row(rule: Rule) -> tuple[float | None, int, float, float | None]:
    due, last = (at.timestamp() if at else None for at in (rule.due, rule.last))
    return due, rule.active, rule.made.timestamp(), last


def _what(rule: Rule) -> dict[str, object]:
    return {
        **_when(rule.when),
        "text": rule.text,
        "called": rule.called,
        "always": rule.always,
        "hours": [rule.hours.begin, rule.hours.end] if rule.hours else None,
        "after": rule.after,
        "deed": rule.deed,
        "agreed": rule.agreed,
        "so": sorted(rule.so),
    }


def _when(when: Time | Condition) -> dict[str, Any]:
    if isinstance(when, Once | Every | Interval | Sun):
        return {"time": times.to_data(when)}
    return {"condition": conditions.to_data(when)}


def _from_row(row: sqlite3.Row) -> Rule:
    what = json.loads(row["what"])
    when = times.from_data(what["time"]) if "time" in what else conditions.from_data(what["condition"])
    due, last = (None if row[name] is None else datetime.fromtimestamp(row[name]) for name in ("due", "last"))
    return Rule(
        Kind(row["kind"]),
        when,
        what["text"],
        what["called"],
        what["always"],
        Hours(*what["hours"]) if what["hours"] else None,
        float(what["after"]),
        what["deed"],
        what["agreed"],
        due,
        bool(row["active"]),
        row["asked"],
        datetime.fromtimestamp(row["made"]),
        last,
        frozenset(what["so"]),
        row["id"],
    )
