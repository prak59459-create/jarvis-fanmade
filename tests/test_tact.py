"""Whether it is a good moment to say something that nobody has asked for."""

from datetime import datetime, timedelta
from typing import Any

import pytest

from jarvis.config import SuggestConfig
from jarvis.initiative.hints import Hint
from jarvis.initiative.tact import Manner, Moment, is_quiet, manner
from jarvis.pc.presence import Stage

NOW = datetime(2027, 1, 6, 15, 20)
CONFIG = SuggestConfig()
DOOR = Hint("home", "door", "ガレージが、しばらく開いたままです。")
PLAN = Hint("plans", "plan", "10分後の15時半から、「会議」です。", hurries=True)
LEAK = Hint("danger", "leak", "キッチンの水漏れセンサーが、水漏れを知らせています。", urgent=True)


def told(hint: Hint, *, hushed: bool = False, ago: float | None = None, count: int = 0, **so: Any) -> Manner:
    moment = Moment(**{"now": NOW, **so})
    last = None if ago is None else NOW - timedelta(minutes=ago)
    return manner(hint, moment, CONFIG, hushed=hushed, last=last, count=count)


def test_what_is_worth_a_word_is_told_to_somebody_who_is_there() -> None:
    assert told(DOOR) is Manner.SPEAK
    assert told(DOOR, idle=3600) is Manner.WAIT
    # They don't touch the computer, but have just talked.
    assert told(DOOR, idle=3600, silent=120) is Manner.SPEAK


@pytest.mark.parametrize(
    "so",
    [
        {"stage": Stage.GAME},
        {"stage": Stage.FILLED},
        {"stage": Stage.PRESENTS},
        {"stage": Stage.NOBODY},
        {"in_call": True},
        {"working": True},
        {"talking": True},
        # They have just said something, and may go on.
        {"silent": 3},
        {"hushed": True},
        {"now": NOW.replace(hour=23)},
        {"now": NOW.replace(hour=6)},
        {"ago": 5},
        {"count": 8},
    ],
    ids=str,
)
def test_what_can_wait_waits_for_a_better_moment(so: dict[str, Any]) -> None:
    assert told(DOOR, **so) is Manner.WAIT


@pytest.mark.parametrize(
    "so",
    [
        *({"stage": Stage.GAME}, {"stage": Stage.FILLED}, {"stage": Stage.NOBODY}),
        *({"working": True}, {"idle": 9999}, {"ago": 5}, {"count": 8}),
    ],
    ids=str,
)
def test_what_is_over_soon_is_told_meanwhile(so: dict[str, Any]) -> None:
    assert told(PLAN, **so) is Manner.SPEAK


@pytest.mark.parametrize(
    "so", [{"stage": Stage.PRESENTS}, {"in_call": True}, {"hushed": True}, {"now": NOW.replace(hour=23)}], ids=str
)  # fmt: skip
def test_where_it_would_disturb_others_it_is_only_shown(so: dict[str, Any]) -> None:
    assert told(PLAN, **so) is Manner.SHOW


def test_nobody_cuts_in_even_if_it_is_over_soon() -> None:
    assert told(PLAN, talking=True) is Manner.WAIT
    assert told(PLAN, silent=3) is Manner.WAIT


def test_danger_knows_no_manners() -> None:
    assert told(LEAK, now=NOW.replace(hour=3), in_call=True, hushed=True, talking=True) is Manner.SPEAK


def test_the_quiet_hours() -> None:
    at = NOW.replace
    assert [hour for hour in range(24) if is_quiet(at(hour=hour), 22, 7)] == [0, 1, 2, 3, 4, 5, 6, 22, 23]
    assert [hour for hour in range(24) if is_quiet(at(hour=hour), 9, 12)] == [9, 10, 11]
    # Never
    assert not any(is_quiet(at(hour=hour), 0, 0) for hour in range(24))
