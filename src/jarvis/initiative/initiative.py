"""Looks around now and then, and tells the user what they may want to know before they ask."""

import asyncio
import logging
import math
import re
import sqlite3
from collections.abc import Callable, Coroutine, Iterator
from contextlib import AbstractAsyncContextManager, nullcontext, suppress
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any, Protocol

from ..agenda import NO_IPAD
from ..config import SuggestConfig
from ..core import instant
from ..core.calls import Call, Calls, Tone
from ..core.events import Aside, Event, EventBus, Panel, Talking, UserSaid
from ..core.hands import CannotDo, Deed, Leave
from ..ending import end
from ..gateway.gateway import Gateway
from ..pc import presence
from ..pc.presence import Stage
from ..routines import answers
from ..routines.routines import Routines
from ..routines.times import Every
from ..store import mark, set_mark
from ..verbs import please
from . import briefing, habits
from .checks import Seen
from .eyes import Eyes
from .hints import DAY, Hint, Told
from .tact import Manner, Moment, manner

log = logging.getLogger(__name__)

# After the start, so long it takes until all that there is at home is known.
_SETTLES = 20.0
_LOOKS = 30.0
# At home something changes all the time, and not every change is worth a look of its own.
_CALM = 1.0
# Whoever comes back after so long has slept, if it is morning.
_A_NIGHT = timedelta(hours=3)
_MORNING, _EVENING = range(4, 11), (*range(19, 24), *range(4))
# That somebody is there is written down only so often.
_WRITTEN = timedelta(minutes=5)
# The reply to 「おはよう」 comes first. After 「おやすみ」 something may still be switched or locked.
_AFTER_THE_REPLY, _UNTIL_ALL_IS_DONE = 1.0, 4.0
# So many seconds the day ahead waits for the weather.
_WAITS_FOR_THE_WEATHER = 30
# This counts as speaking too often, if it is more than the user wants to hear.
_CHATTER = ("home", "pc", "habits")
# What one says about a hint is about what was told within this time.
_JUST_NOW = timedelta(minutes=10)
# A habit is spoken of when it has just shown again.
_JUST_DONE = 600.0
# What is kept in the store
_SEEN, _HUSHED = "user seen", "hushed until"
# For good, or until the user says otherwise
ALWAYS = datetime.max

_GOOD_MORNING = re.compile(r"おはよう(?:ございます)?")
_GOOD_NIGHT = re.compile(r"おやすみ(?:なさい)?")
_NO_GREETING = "設定の「記憶と提案」で「朝と夜のあいさつ」に印を付けると、お伝えできます。"


class Core(Protocol):
    """Who speaks, and asks."""

    calls: Calls

    @property
    def asks(self) -> bool: ...

    async def suggest(
        self, text: str, deed: Deed | None = None, *, tone: Tone | None = Tone.NOTE, outside: bool = False
    ) -> bool | None: ...


class Presence(Protocol):
    """Whether somebody is at the computer, and what they are doing there (see `pc.presence`)."""

    def idle(self) -> float: ...

    def stage(self) -> tuple[Stage, int]: ...

    def others_listen(self) -> bool: ...


class Initiative:
    def __init__(
        self,
        store: sqlite3.Connection,
        bus: EventBus,
        config: SuggestConfig,
        gateway: Gateway,
        routines: Routines,
        eyes: Eyes,
        *,
        name: Callable[[], str] = lambda: "",
        working: Callable[[], bool] = lambda: False,
        loud: Callable[[], AbstractAsyncContextManager[None]] = nullcontext,
        user: Presence = presence,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        """`name`: how the user wants to be called; `working`: whether JARVIS has something to do;
        `loud`: makes sure that it can be heard."""
        self.told = Told(store)
        self.config = config
        self.now = now
        self._store = store
        self._bus = bus
        self._gateway = gateway
        self._routines = routines
        self._eyes = eyes
        self._name = name
        self._working = working
        self._loud = loud
        self._user = user
        self._core: Core | None = None
        self._news = asyncio.Event()
        # Since when each of the things that are worth a word is so
        self._since: dict[str, datetime] = {}
        self._talking = False
        self._talked: datetime | None = None
        # When the user was there for the first time this morning
        self._woke: datetime | None = None
        # What was told last: its number, and when that was
        self._last: tuple[int, datetime] | None = None
        # When JARVIS has last said something that could have waited
        self._chatted: datetime | None = None
        self._telling: asyncio.Task[None] | None = None
        self._doing: set[asyncio.Task[None]] = set()
        # What the screens know: until when it is silent
        self._shown: datetime | None = None
        bus.subscribe(self._hear)

    def stir(self) -> None:
        """Something is different, so it is worth a look."""
        self._news.set()

    async def run(self, core: Core) -> None:
        self._core = core
        try:
            await asyncio.sleep(_SETTLES)
            while True:
                self._news.clear()
                try:
                    await self._look_around()
                except Exception:
                    log.exception("something went wrong while looking around")
                with suppress(TimeoutError):
                    async with asyncio.timeout(_LOOKS):
                        await self._news.wait()
                await asyncio.sleep(_CALM)
        finally:
            await end(*self._doing)

    def _hear(self, event: Event) -> None:
        match event:
            case Talking(now=now):
                self._talking = now
            case UserSaid(text=text):
                self._talked = self.now()
                said = re.sub(r"[\s。、.,!！?？~〜ー]", "", instant.tidy(text))
                if _GOOD_MORNING.fullmatch(said):
                    self._do(self._say_good_morning())
                elif _GOOD_NIGHT.fullmatch(said):
                    self._do(self._say_good_night())
            case _:
                pass

    def woken(self) -> None:
        """The user has made the alarm stop, and that has said good morning already."""
        self._talked = self.now()
        self._do(self._say_good_morning())

    def _do(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.create_task(work)
        self._doing.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task[None]) -> None:
        self._doing.discard(task)
        if not task.cancelled() and (error := task.exception()):
            log.error("JARVIS could not tell something by itself", exc_info=error)

    # What there is to tell

    async def _look_around(self) -> None:
        now = self.now()
        if self.hushed_until != self._shown:
            # The time is over.
            self.show()
        moment = await self._moment(now)
        self._see_whether_somebody_is_up(moment)
        hints = self._noticed(await self._eyes.look(now))
        self._since = {hint.about: self._since.get(hint.about, now) for hint in hints}
        ripe = [hint for hint in hints if self._is_ripe(hint, now)]
        for hint in ripe:
            if hint.urgent:
                self._do(self._warn(hint))
        if self._telling and not self._telling.done():
            return
        # What is over soon comes first.
        for hint in sorted((hint for hint in ripe if not hint.urgent), key=lambda hint: not hint.hurries):
            match self._manner(hint, moment):
                case Manner.SPEAK:
                    self._telling = self._do(self._tell(hint))
                    return
                case Manner.SHOW:
                    self._note(hint)
                    self._bus.publish(Aside(hint.text))
                case Manner.WAIT:
                    pass

    def _noticed(self, seen: Seen) -> list[Hint]:
        """All that is worth a word just now, and that the user wants to hear of."""
        found = [*self._this_morning(seen), *self._eyes.notice(seen), *self._habit(seen.now)]
        return [hint for hint in found if hint.subject in self.config.subjects]

    def _is_ripe(self, hint: Hint, now: datetime) -> bool:
        so_long = now - self._since[hint.about]
        return so_long >= timedelta(seconds=hint.lasting) and self.told.may_come(hint, now)

    def _this_morning(self, seen: Seen) -> Iterator[Hint]:
        if self._woke is None or seen.now.hour not in _MORNING or self._woke.date() != seen.now.date():
            return
        waited = (seen.now - self._woke).total_seconds()
        if not self._eyes.awaits_the_weather or waited > _WAITS_FOR_THE_WEATHER:
            yield self._good_morning(seen, f"{briefing.greeting(self._name())}")

    def _good_morning(self, seen: Seen, greeting: str = "") -> Hint:
        """What the day brings. It is told once, whoever has said good morning first."""
        text = f"{greeting}{briefing.morning(seen)}"
        return Hint("greeting", "morning", text, again=DAY / 2, outside=bool(seen.plans))

    def _habit(self, now: datetime) -> Iterator[Hint]:
        """What was done just now, if the user does that at this time again and again."""
        last = next(iter(self._gateway.record.latest(1)), None)
        if last is None or not habits.counts(last) or not 0 <= now.timestamp() - last.at < _JUST_DONE:
            return
        found = habits.find(self._gateway.record.since((now - habits.WINDOW).timestamp()), last.what, now)
        if found is None:
            return
        wish = please(found.what)
        deed = self._routines.every(Every(found.hour, found.minute, found.weekdays), wish)
        if deed and wish != found.what:
            offer = replace(deed, question="これからは、自動でしましょうか。")
            text = f"{found.when}に、いつも{wish}いますね。"
            yield Hint("habits", f"habit {found.what}", text, lambda: offer, again=90 * DAY)

    # When it is told

    async def _moment(self, now: datetime) -> Moment:
        """How it is just now, and what the user is doing."""

        def look() -> tuple[Stage, float, bool]:
            return self._user.stage()[0], self._user.idle(), self._user.others_listen()

        stage, idle, in_call = await asyncio.to_thread(look)
        silent = (now - self._talked).total_seconds() if self._talked else math.inf
        return Moment(now, stage, idle, silent, in_call, talking=self._busy_talking, working=self._working())

    @property
    def _busy_talking(self) -> bool:
        core = self._core
        return self._talking or (core is not None and (core.asks or core.calls.now is not None))

    def _manner(self, hint: Hint, moment: Moment) -> Manner:
        today = moment.now.replace(hour=0, minute=0, second=0, microsecond=0)
        return manner(
            *(hint, moment, self.config),
            hushed=self.hushed_until is not None,
            last=self._chatted,
            count=self.told.count(today, _CHATTER),
        )

    def _see_whether_somebody_is_up(self, moment: Moment) -> None:
        """Notes that the user is there, and since when this morning."""
        now = moment.now
        if min(moment.idle, moment.silent) > 60:
            return
        known = mark(self._store, _SEEN)
        before = datetime.fromisoformat(known) if known else None
        if before is None or not timedelta() <= now - before < _WRITTEN:
            set_mark(self._store, _SEEN, now.isoformat())
        if before and now - before >= _A_NIGHT and now.hour in _MORNING:
            self._woke = now

    # How it is told

    def _note(self, hint: Hint) -> int:
        now = self.now()
        number = self.told.note(hint, now)
        self._last = number, now
        if hint.subject in _CHATTER and not hint.hurries:
            self._chatted = now
        return number

    async def _tell(self, hint: Hint, tone: Tone | None = Tone.NOTE) -> None:
        assert self._core
        number = self._note(hint)
        answer = await self._core.suggest(hint.text, self._offer(hint), tone=tone, outside=hint.outside)
        if answer is not None:
            self.told.answered(number, "yes" if answer else "no")

    def _offer(self, hint: Hint) -> Deed | None:
        """What JARVIS could do about it, if it may."""
        try:
            deed = hint.deed() if hint.deed else None
        except CannotDo:
            return None
        return deed if deed and self._gateway.guarded(deed).leave is not Leave.REFUSED else None

    async def _warn(self, hint: Hint) -> None:
        """Rings until somebody reacts."""
        assert self._core
        self._note(hint)
        while hint.about in self._since:
            async with self._loud():
                call = Call(Tone.ALARM, hint.text, answers.hears(Tone.ALARM, hint.text))
                reaction = await self._core.calls.make(call)
            if reaction is None or not reaction.later:
                return
            await asyncio.sleep(reaction.later)

    async def _say_good_morning(self) -> None:
        """What the day brings, for somebody who is up already."""
        if "greeting" not in self.config.subjects or self.now().hour not in _MORNING:
            return
        await self._until_it_is_quiet(_AFTER_THE_REPLY)
        waited = 0
        while self._eyes.awaits_the_weather and waited < _WAITS_FOR_THE_WEATHER:
            await asyncio.sleep(1)
            waited += 1
        hint = self._good_morning(await self._eyes.look(self.now()))
        if self._core and self.told.may_come(hint, self.now()):
            await self._tell(hint, None)

    async def _say_good_night(self) -> None:
        """What should be seen to before the user goes to bed."""
        if "greeting" not in self.config.subjects or self.now().hour not in _EVENING:
            return
        await self._until_it_is_quiet(_UNTIL_ALL_IS_DONE)
        seen = await self._eyes.look(self.now())
        open_ones = self._eyes.what_is_open(seen)
        said = briefing.night(seen, self._routines.rules.all, open_ones)
        offer = next((hint.deed for hint in open_ones if self._offer(hint)), None)
        hint = Hint("greeting", "night", said, offer, again=3600, outside=bool(seen.plans))
        if said and self._core and self.told.may_come(hint, self.now()):
            await self._tell(hint, None)

    async def says_every_morning(self, what: str) -> str:
        """What somebody may expect who wants to be told this when they are up."""
        if "greeting" not in self.config.subjects:
            return _NO_GREETING
        seen = await self._eyes.look(self.now())
        missing = ""
        if "予報" in what or "天気" in what:
            unknown = seen.weather is None and not self._eyes.awaits_the_weather
            missing += "天気は、設定の「全般」で「天気の場所」を選ぶと、分かります。" if unknown else ""
        if ("予定" in what or "スケジュール" in what) and seen.plans is None:
            missing += NO_IPAD
        when = "朝、「おはよう」と言われたときか、パソコンの前に来られたとき"
        return f"はい。{when}に、天気と予定をお伝えします。{missing}"

    def says_at_night(self) -> str:
        if "greeting" not in self.config.subjects:
            return _NO_GREETING
        return "はい。「おやすみ」と言われたときに、開いているところがあれば、お伝えします。"

    async def _until_it_is_quiet(self, after: float) -> None:
        await asyncio.sleep(after)
        while self._busy_talking or self._working():
            await asyncio.sleep(0.2)

    async def report(self, work: str) -> str:
        """How everything is, for somebody who wants to know. `work`: what JARVIS does, in a sentence."""
        seen = await self._eyes.look(self.now(), closely=True)
        wrong = [hint for hint in self._eyes.notice(seen) if hint.subject != "plans"]
        return briefing.report(seen, wrong, self._routines.rules.all, work)

    # What the user says about it

    @property
    def told_just_now(self) -> int | None:
        """The number of what was told last, if that is not long ago."""
        return self._last[0] if self._last and self.now() - self._last[1] < _JUST_NOW else None

    @property
    def hushed_until(self) -> datetime | None:
        """Until when JARVIS is not to speak by itself; None if it may."""
        known = mark(self._store, _HUSHED)
        until = datetime.fromisoformat(known) if known else None
        return until if until and self.now() < until else None

    def hush(self, until: datetime | None) -> None:
        """None: it may speak again."""
        set_mark(self._store, _HUSHED, until.isoformat() if until else "")
        self.show()

    @property
    def next_morning(self) -> datetime:
        """When the day begins for which 「今日はもう話しかけないで」 does not count any more."""
        now = self.now()
        morning = now.replace(hour=max(1, self.config.quiet_to), minute=0, second=0, microsecond=0)
        return morning if morning > now else morning + timedelta(days=1)

    def refuse(self, number: int, *, never: bool) -> None:
        """What was told under this number is not told again, or may be after all."""
        self.told.answered(number, "never" if never else "")
        self.show()

    def allow_again(self, about: str) -> None:
        """What the user did not want to hear of any more may be told again."""
        self.told.allow_again(about)
        self.show()

    def show(self) -> None:
        """Tells the screens whether JARVIS speaks by itself, and of what it is not to speak again."""
        self._shown = until = self.hushed_until
        content = {
            "quiet": until is not None,
            # Seconds since 1970; None if it is for good
            "until": until.timestamp() if until and until != ALWAYS else None,
            "refused": [{"about": one.about, "text": one.said} for one in self.told.refused],
        }
        self._bus.publish(Panel("suggest", content))
