"""Whether it is a good moment to say something that nobody has asked for."""

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from ..config import SuggestConfig
from ..pc.presence import Stage
from .hints import Hint

# Whoever has touched the computer, or talked to JARVIS, within so many seconds is there.
_THERE, _TALKED = 300.0, 600.0
# JARVIS does not cut in while somebody is talking with it.
_PAUSE = 10.0
# So long there is peace after one.
_APART = timedelta(minutes=20)


class Manner(StrEnum):
    SPEAK = "speak"
    # Somebody else would hear it, or wake up. So it is only to be read.
    SHOW = "show"
    WAIT = "wait"


@dataclass(frozen=True)
class Moment:
    """How it is just now."""

    now: datetime
    stage: Stage = Stage.FREE
    # For how many seconds nobody has used the computer, and for how many the user has not said a word
    idle: float = 0.0
    silent: float = math.inf
    in_call: bool = False
    # JARVIS is saying or asking something,
    talking: bool = False
    # or has something to do.
    working: bool = False


def manner(
    hint: Hint,
    moment: Moment,
    config: SuggestConfig,
    *,
    hushed: bool = False,
    last: datetime | None = None,
    count: int = 0,
) -> Manner:
    """`hushed`: the user does not want to be spoken to; `last`: when JARVIS did that, and how often today."""
    if hint.urgent:
        return Manner.SPEAK
    if moment.talking or moment.silent < _PAUSE:
        return Manner.WAIT
    disturbs = (
        hushed
        or moment.in_call
        or moment.stage is Stage.PRESENTS
        or is_quiet(moment.now, config.quiet_from, config.quiet_to)
    )
    if hint.hurries:
        return Manner.SHOW if disturbs else Manner.SPEAK
    there = moment.idle < _THERE or moment.silent < _TALKED
    if disturbs or not there or moment.working or moment.stage is not Stage.FREE:
        return Manner.WAIT
    often = count >= config.most or (last is not None and timedelta() <= moment.now - last < _APART)
    return Manner.WAIT if often else Manner.SPEAK


def is_quiet(now: datetime, begins: int, ends: int) -> bool:
    """Whether it is one of the hours from the one to the other, which may be on the next day."""
    return begins <= now.hour < ends if begins <= ends else now.hour >= begins or now.hour < ends
