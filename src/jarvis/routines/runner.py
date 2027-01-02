"""Does what was set for later, when its time has come or what it waits for has happened."""

import asyncio
import logging
from collections.abc import Callable, Coroutine
from contextlib import AbstractAsyncContextManager, nullcontext, suppress
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any, Protocol

from ..core import instant
from ..core.calls import Call, Calls, Tone
from ..ending import end
from ..pc.wake import Waker
from . import answers, conditions, talk
from .conditions import Begins, Crosses, Opens, Those, World
from .rules import Kind, Rule, Rules
from .times import Every, Interval, Once
from .watch import Watch

log = logging.getLogger(__name__)

# After the start, so long it takes until all that there is at home is known.
_SETTLES = 5.0
# So often the clock is looked at in any case: somebody may have set it, or the computer has slept.
_LOOKS = 15.0
# So often it is looked which apps are open, if anybody waits for one.
_LOOKS_FOR_APPS = 3.0
# What is later than this is not done any more. The user hears of it instead,
_TOO_LATE = timedelta(minutes=5)
# and if it comes again anyway, only within this time.
_STILL_MATTERS = timedelta(hours=3)
# What happens again and again counts once within this time: a door that is opened and closed and opened.
_APART = timedelta(seconds=10)
# At these hours nobody has to be told to drink a glass of water, unless they have used the computer lately.
_NIGHT, _LATELY = range(0, 6), 600.0
# The computer wakes so long before it is time, and does not fall asleep so long before.
_WAKES_BEFORE = timedelta(seconds=20)
_STAYS_AWAKE = timedelta(minutes=2)

_TONES = {Kind.TIMER: Tone.TIMER, Kind.ALARM: Tone.ALARM}


class Core(Protocol):
    """Who calls the user, and does what they have wanted."""

    calls: Calls

    def announce(self, text: str, tone: Tone | None = None) -> None: ...

    async def carry_out(self, wish: str, *, agreed: str = "", because: str = "") -> None: ...


class Around(World, Protocol):
    async def look(self) -> None:
        """Sees which apps are open."""


class Runner:
    def __init__(
        self,
        rules: Rules,
        world: Around,
        core: Core,
        *,
        waker: Waker,
        wakes: Callable[[], bool] = lambda: True,
        loud: Callable[[], AbstractAsyncContextManager[None]] = nullcontext,
        idle: Callable[[], float] = lambda: 0.0,
        woken: Callable[[], None] = lambda: None,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        """`wakes`: whether the computer may be woken from sleep; `loud`: makes sure that it can be heard;
        `idle`: for how many seconds nobody has used the computer; `woken`: an alarm has got the user up."""
        self.rules = rules
        self._world = world
        self._core = core
        self._waker = waker
        self._wakes = wakes
        self._loud = loud
        self._idle = idle
        self._woken = woken
        self._now = now
        self._news = asyncio.Event()
        self._watches: dict[int, Watch] = {}
        # One call after the other, and the rules that are being called for
        self._one_at_a_time = asyncio.Lock()
        self._calling: set[int] = set()
        self._doing: set[asyncio.Task[None]] = set()

    def stir(self) -> None:
        """Something is different: a rule, or something that one waits for."""
        self._news.set()

    async def run(self) -> None:
        try:
            await asyncio.sleep(_SETTLES)
            self._begin()
            while True:
                self._news.clear()
                try:
                    if self._waits_for_apps:
                        await self._world.look()
                except Exception:
                    log.exception("the apps can't be seen")
                now = self._now()
                for look in (self._look_at_the_clock, self._look_around, self._keep_awake):
                    try:
                        look(now)
                    except Exception:
                        # Whatever it was, the alarm clock goes on.
                        log.exception("something went wrong while %s", look.__name__)
                with suppress(TimeoutError):
                    async with asyncio.timeout(self._pause(now)):
                        await self._news.wait()
        finally:
            await end(*self._doing)
            self._waker.close()

    @property
    def _waits_for_apps(self) -> bool:
        return any(rule.active and isinstance(rule.condition, Opens) for rule in self.rules.all)

    def _pause(self, now: datetime) -> float:
        """How long there is nothing to do, as far as that is known."""
        due = [(rule.due - now).total_seconds() for rule in self.rules.all if rule.active and rule.due]
        soon = [seconds for watch in self._watches.values() if (seconds := watch.soon(now)) is not None]
        return max(0.01, min([_LOOKS_FOR_APPS if self._waits_for_apps else _LOOKS, *due, *soon]))

    def _keep_awake(self, now: datetime) -> None:
        due = next(
            (r.due for r in self.rules.all if r.active and r.due and not isinstance(r.when, Interval)), None
        )
        self._waker.stay_awake(bool(self._doing) or (due is not None and due - now < _STAYS_AWAKE))
        wakes = due - _WAKES_BEFORE if due and self._wakes() else None
        self._waker.wake_at(wakes if wakes and wakes > now else None)

    # By the clock

    def _look_at_the_clock(self, now: datetime) -> None:
        missed = []
        for rule in self.rules.all:
            if not rule.active or rule.due is None or rule.due > now:
                continue
            late = now - rule.due
            if rule.repeats:
                self.rules.put(replace(rule, due=rule.next(now), last=now))
            else:
                self.rules.drop(rule.id)
            if late <= _TOO_LATE:
                if not self._nobody_needs_it(rule, now):
                    self._start(rule)
            elif not rule.repeats or (
                _reminds(rule) and isinstance(rule.when, Every) and late < _STILL_MATTERS
            ):
                missed.append(rule)
        if missed:
            self._core.announce(talk.missed(missed), Tone.NOTE)

    def _nobody_needs_it(self, rule: Rule, now: datetime) -> bool:
        return isinstance(rule.when, Interval) and now.hour in _NIGHT and self._idle() > _LATELY

    # By what happens

    def _begin(self) -> None:
        """JARVIS has started, and that may be what somebody waits for."""
        now = self._now()
        for rule in self.rules.all:
            if rule.active and isinstance(rule.condition, Begins) and _matters(rule, now):
                self._happens(rule, frozenset(), now)

    def _look_around(self, now: datetime) -> None:
        watches = {}
        for rule in self.rules.all:
            if not rule.active or (condition := rule.condition) is None:
                continue
            watch = self._watches.get(rule.id)
            if watch is None or watch.condition != condition:
                watch = Watch(condition, rule.so)
            watches[rule.id] = watch
            those = watch.look(self._world, now, matters=_matters(rule, now))
            if isinstance(condition, Crosses) and watch.told != rule.so:
                # Or it would be over the line anew with the next start.
                rule = replace(rule, so=watch.told)
                self.rules.put(rule)
            if those:
                self._happens(rule, those, now)
        self._watches = watches

    def _happens(self, rule: Rule, those: Those, now: datetime) -> None:
        assert rule.condition
        if rule.repeats and rule.last and timedelta() <= now - rule.last < _APART:
            return
        happened = conditions.happened(rule.condition, rule.called, those, self._world)
        log.info("rule %d: %s", rule.id, happened)
        if rule.repeats:
            self.rules.put(replace(rule, last=now))
        else:
            self.rules.drop(rule.id)
        if rule.after:
            self._put_off(rule, rule.after, happened, now)
        else:
            self._start(rule, happened)

    def _put_off(self, rule: Rule, seconds: float, happened: str, now: datetime) -> None:
        """From here on it is the clock that tells when."""
        at = now + timedelta(seconds=seconds)
        text = rule.text if rule.kind is Kind.TASK else talk.at_its_time(rule, now, happened)
        number = 0 if rule.repeats else rule.id
        self.rules.add(
            Rule(
                rule.kind,
                Once(at),
                text,
                deed=rule.deed,
                agreed=rule.agreed,
                due=at,
                asked=rule.asked,
                made=now,
                id=number,
            )
        )

    # Then

    def _start(self, rule: Rule, happened: str = "") -> None:
        if rule.kind is Kind.TASK:
            agreed = rule.deed if rule.agreed else ""
            because = happened or instant.ITS_TIME
            self._do(self._core.carry_out(rule.text, agreed=agreed, because=because))
        elif _reminds(rule) and rule.repeats and not isinstance(rule.when, Every):
            # It comes again before long, so it is no reason to insist.
            self._core.announce(talk.at_its_time(rule, self._now(), happened), Tone.NOTE)
        elif rule.id not in self._calling:
            self._do(self._call(rule, happened))

    def _do(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        self._doing.add(task)
        task.add_done_callback(self._done)

    def _done(self, task: asyncio.Task[None]) -> None:
        self._doing.discard(task)
        if not task.cancelled() and (error := task.exception()):
            log.error("something that was to be done later has failed", exc_info=error)
        # Now the computer may fall asleep.
        self.stir()

    async def _call(self, rule: Rule, happened: str) -> None:
        def says() -> str:
            return talk.at_its_time(rule, self._now(), happened)

        tone = _TONES.get(rule.kind, Tone.NOTE)
        self._calling.add(rule.id)
        try:
            async with self._one_at_a_time, self._loud() if tone is not Tone.NOTE else nullcontext():
                text = says()
                call = Call(tone, text, answers.hears(tone, text), says)
                reaction = await self._core.calls.make(call)
        finally:
            self._calling.discard(rule.id)
        if reaction and reaction.later:
            self._once_more(rule, happened, reaction.later)
        elif reaction and rule.kind is Kind.ALARM:
            self._woken()

    def _once_more(self, rule: Rule, happened: str, seconds: float) -> None:
        """「あと5分」. What comes every day stays as it is, and this is another one."""
        now = self._now()
        at = now + timedelta(seconds=seconds)
        when = Once(at, seconds if rule.kind is Kind.TIMER else 0.0)
        text = talk.at_its_time(rule, now, happened) if happened else rule.text
        number = 0 if self.rules.get(rule.id) else rule.id
        self.rules.add(Rule(rule.kind, when, text, due=at, asked=rule.asked, made=now, id=number))


def _matters(rule: Rule, now: datetime) -> bool:
    return rule.hours is None or rule.hours.hold(now)


def _reminds(rule: Rule) -> bool:
    return rule.kind is Kind.REMINDER
