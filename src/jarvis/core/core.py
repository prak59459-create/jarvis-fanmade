"""JARVIS CORE: takes what the user says and decides who answers.

Fixed replies come first, then the quick model for small talk. Everything
else goes to the experts as a background task, so the conversation can go on
meanwhile: the router says what a request takes, and the pool who can do it.
"""

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, AbstractContextManager, aclosing, nullcontext
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, Protocol

from . import instant, prompts, router
from .calls import Bell, Calls, Tone
from .cloud import PROVIDERS, plainly
from .conversation import Conversation, Turn
from .events import (
    Aside,
    Asking,
    Errand,
    ErrandOver,
    Errands,
    EventBus,
    JarvisSaid,
    LookedUp,
    Opinion,
    Outcome,
    Preferred,
    Problem,
    Source,
    State,
    StateChanged,
    UserSaid,
    WaitsForYes,
)
from .expert import HERE, Assignment, Expert, NeedsTheHands, NeedsTheWeb, unless_it_gives_up, weight
from .hands import CannotDo, Deed, Hands, Leave, NoHands
from .instant import Action, Instant, Work
from .mind import Known, Mind, NoMind
from .model import ModelError, ModelMissing, ModelTooSlow, ModelUnreachable, TooLong
from .pool import Pool
from .quick import QuickAI
from .router import Job, Route, Switch
from .tasks import Slots, Task, TaskManager, TaskStatus, WorkFailed
from .text import Segment, SentenceSplitter, cut, speakable, without_label

log = logging.getLogger(__name__)

# How long the first reply may wait for the news that the work has begun.
_START_LIMIT = 3.0
# How long several AIs may take for the same question, and how long the others may still take once two
# have answered. Whoever has not answered by then is left out.
_ALL_ANSWER_LIMIT = 60.0
_LATE_ANSWER_LIMIT = 10.0
# The free services answer only so much per minute. That is waited for if it takes no longer than this.
_WORTH_WAITING = 30.0
# How much of the conversation an AI service gets to read. The free ones allow only so many words per minute.
_MOST_LETTERS = 3000
# So much of the words that a request goes on with still tells what it is about.
_LONGEST_WISH = 400
# A question that JARVIS asked longer ago than this is no longer waiting for an answer.
_QUESTION_LIMIT = 60.0
# What is done within this time needs no announcement: the user hears at once that it is done.
_AT_ONCE = 1.5
# So often it is looked whether another question can be asked.
_ONE_BY_ONE = 0.5


class Consent(StrEnum):
    """Whether questions may go to AI services on the internet to be thought about."""

    ASK = "ask"
    GIVEN = "auto"
    REFUSED = "off"


class Speech(Protocol):
    """One reply being read aloud; more sentences can follow until it is closed."""

    def feed(self, sentence: str) -> None: ...

    def close(self) -> None: ...


class Mouth(Protocol):
    """Reads replies aloud."""

    def open(self, *, urgent: bool, on_start: Callable[[], None], tone: Tone | None = None) -> Speech:
        """Starts a reply. An urgent one goes ahead of those that are still waiting.

        `tone`: it begins with this sound, because nobody expects it.
        """

    def ring(self, tone: Tone, text: Callable[[], str]) -> Bell:
        """Rings and says what for, until that is stopped."""

    @property
    def talking(self) -> bool:
        """Whether a reply is being read."""

    def interrupt(self) -> bool:
        """Ends the reply that is being read; False if there was none."""

    def stop(self) -> None:
        """Ends that reply and all that are waiting."""

    def hold(self) -> AbstractContextManager[None]:
        """No new reply begins while this is held."""


@dataclass(frozen=True)
class _Question:
    """JARVIS has asked something that takes a yes or a no: whether it may send something out, or do it."""

    turn: Turn
    yes: Callable[[], Awaitable[None]]
    no: Callable[[], Awaitable[None]]
    # The user has said something else instead, or nothing for a long time.
    dropped: Callable[[], None] = lambda: None
    # They have said nothing at all.
    ignored: Callable[[], None] = lambda: None
    # It is about sending something out.
    sends: bool = False


class Core:
    def __init__(
        self,
        *,
        quick: QuickAI,
        pool: Pool,
        mouth: Mouth,
        bus: EventBus,
        progress_after: float,
        consent: Consent = Consent.ASK,
        first: str = HERE,
        hands: Hands | None = None,
        mind: Mind | None = None,
        on_sleep: Callable[[], None] = lambda: None,
    ) -> None:
        self.state = State.IDLE
        self.mind = mind or NoMind()
        self.conversation = Conversation(on_reply=self.mind.keep)
        self.tasks = TaskManager(on_change=self._refresh_state)
        # Who starts, and whether anybody outside may be asked.
        self._first = self._usual_first = first
        self.consent = self._usual_consent = consent
        # Whoever works on the GPU has it alone.
        self.gpu = Slots(1)
        self.hands = hands or NoHands()
        self._quick = quick
        self._pool = pool
        self._mouth = mouth
        self._bus = bus
        self._progress_after = progress_after
        self._on_sleep = on_sleep
        self.calls = Calls(mouth.ring, bus)
        self._question: _Question | None = None
        self._question_expires: asyncio.TimerHandle | None = None
        self._errands: tuple[Errand, ...] = ()
        self._hinted = False
        # Whether the last thing that was changed is who answers.
        self._switched = False
        self._listening = False
        self._one_at_a_time = asyncio.Lock()

    @property
    def first(self) -> str:
        """Who starts when the user names nobody."""
        return self._first

    @first.setter
    def first(self, who: str) -> None:
        self._first = who
        self._bus.publish(Preferred(who))

    @property
    def listening(self) -> bool:
        return self._listening

    @listening.setter
    def listening(self, now: bool) -> None:
        self._listening = now
        self._refresh_state()

    @property
    def asks(self) -> bool:
        """Whether JARVIS waits for a yes or a no."""
        return self._question is not None

    def expects(self, text: str) -> bool:
        """Whether this answers what JARVIS has called or asked the user for. Then its name is not needed."""
        if self.calls.understands(instant.tidy(text)):
            return True
        return self.asks and instant.yes_or_no(text) is not None and not instant.is_murmur(text)

    async def handle(self, text: str, *, by_voice: bool, heard: float | None = None) -> None:
        """Answers one utterance, or gets the answer under way. `heard` is when the user stopped talking."""
        text = text.strip()
        if not text:
            return
        heard = heard or time.perf_counter()
        async with self._one_at_a_time:
            turn = self.conversation.add(text, by_voice=by_voice, heard=heard)
            self._bus.publish(UserSaid(turn.id, text, by_voice))
            with self._mouth.hold():
                try:
                    await self._answer(turn)
                except Exception as error:
                    self._tell_failure(turn, error)

    async def _answer(self, turn: Turn) -> None:
        if reaction := self.calls.take(instant.tidy(turn.user)):
            self.conversation.forget(turn)
            if reaction.said:
                self._say(turn, reaction.said, Source.INSTANT)
            return
        asked = self.conversation.answers_a_question(turn)
        fixed = instant.match(turn.user)
        nods = fixed is not None and fixed.action is Action.NOD
        if nods and turn.by_voice and self._mouth.talking and not asked and not self._question:
            # Somebody who says 「へえ」 wants to hear the rest.
            self.conversation.forget(turn)
            return
        interrupted = self._mouth.interrupt()
        if await self._settle_question(turn):
            return
        if fixed and not (nods and asked):
            also = self._goes_with(fixed, instant.tidy(turn.user))
            await self._reply_instantly(turn, fixed, interrupted)
            if also:
                self._do_quietly(turn, also)
            return
        text = instant.tidy(turn.user)
        wish = router.switch(text)
        if wish and (self._switched or not router.leaves_open_what(text)):
            self._switch(turn, wish)
            return
        try:
            deed = self.hands.grasp(text)
        except CannotDo as why:
            self._tell(turn, str(why))
            return
        if deed:
            await self._go_about(turn, deed)
            return
        if wish:
            self._switch(turn, wish)
            return
        work = Work.NOD if nods else instant.work_for(text)
        routes = router.split(text)
        if work is None and len(routes) == 1 and not routes[0].ask and not self.hands.concerns(text):
            # It only sounds as if it told something: no reason to look anything up.
            routes = [replace(routes[0], job=Job.TALK)]
            if not asked and (reply := await self._quick.reply(text)):
                self._say(turn, reply, Source.QUICK)
                turn.finish(reply, Source.QUICK)
                return
        past = self.conversation.before(turn)
        routes = [self._in_context(turn, route, past) for route in routes]
        await self._delegate(turn, routes, work or Work.CHAT)

    def announce(self, text: str, tone: Tone | None = None) -> None:
        """Says something that is not a reply."""
        self._bus.publish(JarvisSaid(0, text, Source.NOTICE))
        _read(self._mouth.open(urgent=False, on_start=lambda: None, tone=tone), text)

    def attend(self, called: float) -> None:
        """Stops talking and asks what the user wants. `called` is when they clapped."""

        if self.calls.hush():
            # They only want it to stop.
            return

        def begun() -> None:
            log.info("the claps were answered after %.0f ms", (time.perf_counter() - called) * 1000)

        self._mouth.interrupt()
        self._bus.publish(JarvisSaid(0, instant.CALLED, Source.INSTANT))
        _read(self._mouth.open(urgent=True, on_start=begun), instant.CALLED)

    async def stop(self) -> bool:
        """Falls silent and drops all work; False if there was nothing to stop. If it rings, only that ends."""
        called = self.calls.now is not None
        if self.calls.hush():
            # That is what is to stop, and not the work.
            return True
        speaking = self._mouth.interrupt() or called
        self._mouth.stop()
        self._drop_question()
        return await self.tasks.cancel_all() > 0 or speaking

    async def _reply_instantly(self, turn: Turn, fixed: Instant, interrupted: bool) -> None:
        text = fixed.text
        if fixed.action is Action.NOD and not text:
            if turn.by_voice:
                self.conversation.forget(turn)
                return
            text = instant.NOD
        if fixed.action is Action.STOP:
            stopped = await self.stop()
            text = instant.STOPPED if stopped or interrupted else instant.NOTHING_TO_STOP
        elif fixed.action is Action.REPEAT:
            text = self.conversation.last_reply() or instant.NOTHING_TO_REPEAT
        self._say(turn, text, Source.INSTANT)
        if fixed.action is not Action.REPEAT:
            turn.finish(text, Source.INSTANT)
        if fixed.action is Action.SLEEP:
            self._on_sleep()

    def _switch(self, turn: Turn, wish: tuple[str, ...]) -> None:
        """Changes who does the work from now on."""
        who = wish[0]
        said = instant.switched(who)
        self._switched = who is not Switch.AUTO
        match who:
            case Switch.NEVER_OUTSIDE:
                self.first, self.consent = HERE, Consent.REFUSED
            case Switch.AUTO:
                self.first, self.consent = self._usual_first, self._usual_consent
            case Switch.WITHOUT_ASKING:
                if missing := self.missing(Switch.CLOUD):
                    said = instant.NOBODY_OUTSIDE
                    self._bus.publish(Problem(missing))
                else:
                    self.consent = Consent.GIVEN
            case _ if missing := self.prefer(who):
                said = instant.NOBODY_OUTSIDE
                self._bus.publish(Problem(missing))
            case Switch.LOCAL | Switch.CLOUD:
                pass
            case _:
                said = instant.switched(self._pool.spoken(who))
        self._say(turn, said, Source.INSTANT)
        turn.finish(said, Source.INSTANT)

    def prefer(self, who: str) -> str:
        """Lets HERE, "cloud" or a service answer first from now on; says why if that is not possible."""
        if missing := self.missing(who):
            return missing
        self.first, self._switched = who, True
        if who != HERE and self.consent is Consent.REFUSED:
            self.consent = self._usual_consent
        return ""

    def missing(self, who: str) -> str:
        """Why somebody can't be asked at all, and what the user could do about it; empty if they can."""
        if who == HERE:
            return ""
        if self._usual_consent is Consent.REFUSED:
            return "クラウドの AI は使わない設定になっています。設定の「クラウド」で変えられます。"
        return self._pool.missing(who)

    def _in_context(self, turn: Turn, route: Route, past: list[Turn]) -> Route:
        """「ジェミニに聞いて」 and 「調べて」 mean the last question; what follows a search is about its result."""
        # Only the expert here gets to use the hands.
        may_do = route.ask in ((), (HERE,)) and bool(self.hands.tools())
        if route.job is Job.DO and not may_do:
            route = replace(route, job=Job.TALK)
        elif may_do and past and self._goes_on(turn, route, past[-1]):
            return replace(route, job=Job.DO, after=past[-1].by_hand)
        elif may_do and self.hands.concerns(route.text):
            return replace(route, job=Job.DO)
        elif not route.ask and self.mind.knows(route.text):
            # Neither the web nor anybody else could tell.
            return replace(route, job=Job.TALK if route.job is Job.SEARCH else route.job, ask=(HERE,))
        if not past:
            return route if route.text else replace(route, text=turn.user)
        before = past[-1]
        if not route.text:
            return replace(
                route,
                text=before.user,
                job=Job.SEARCH if route.job is Job.SEARCH else router.job_for(before.user),
            )
        if router.leans_on_the_rest(route.text):
            if before.private and not route.ask:
                # Nobody outside would know what is meant.
                return replace(route, ask=(HERE,))
            if before.looked_up and route.job is Job.TALK:
                return replace(route, job=Job.SEARCH)
        return route

    def _goes_on(self, turn: Turn, route: Route, before: Turn) -> bool:
        """「もう一つ足して」 after something that took the hands takes them as well, and so does the answer
        to what JARVIS wants to know about it."""
        if not before.by_hand or route.job not in (Job.TALK, Job.DO):
            return False
        return router.goes_on(route.text) or self.conversation.answers_a_question(turn)

    async def _delegate(self, turn: Turn, routes: list[Route], work: Work, *, agreed: bool = False) -> None:
        """Hands the turn to the experts, and says so once that is true. `agreed`: it may leave the computer."""
        turn.user = routes[0].text
        self._tell_who_is_missing(routes)
        turns = [turn]
        for route in routes[1:]:
            turns.append(self.conversation.add(route.text, by_voice=turn.by_voice, heard=turn.heard))
        jobs = [
            _Job(self, t, r, agreed, one_of_many=len(routes) > 1) for t, r in zip(turns, routes, strict=True)
        ]
        tasks = [self.tasks.submit(job.route.text, job.work) for job in jobs]
        starts = await asyncio.gather(*(task.outcome_of_start(_START_LIMIT) for task in tasks))
        if TaskStatus.RUNNING in starts:
            self._say(turn, self._starting(jobs, work), Source.INSTANT)
        elif TaskStatus.QUEUED in starts:
            search = all(job.route.job is Job.SEARCH for job in jobs)
            self._say(turn, instant.SEARCH_QUEUED if search else instant.QUEUED, Source.INSTANT)
        for job in jobs:
            job.acknowledged.set()

    def _starting(self, jobs: list["_Job"], work: Work) -> str:
        """What to say now that the work has begun: who does it is known by now."""
        if len(jobs) > 1:
            return instant.SHARED_OUT
        expert, wanted = jobs[0].expert, jobs[0].route.ask
        if expert is None:
            return instant.ASKING_EVERYBODY
        if expert.search:
            if wanted and expert.id not in wanted and Switch.CLOUD not in wanted:
                return instant.looks_up_instead(self._pool.spoken(wanted[0]), expert.spoken)
            return instant.starting(Work.SEARCH)
        if not wanted or expert.id == HERE:
            absent = wanted and HERE not in wanted
            return instant.not_there(self._pool.spoken(wanted[0])) if absent else instant.starting(work)
        return instant.i_ask(expert.spoken)

    def _tell_who_is_missing(self, routes: list[Route]) -> None:
        """What the user could do about it is only shown, not said."""
        for route in routes:
            missing = next((why for who in route.ask if (why := self.missing(who))), "")
            if not missing and route.job is Job.SEARCH and self.consent is not Consent.REFUSED:
                missing = self._pool.missing_search() if not self._hinted else ""
                self._hinted = True
            if missing:
                self._bus.publish(Problem(missing))

    def _may_go_out(self, route: Route, who: Expert) -> bool:
        """Whether a question may be sent to this AI service without asking first.

        A wish for one service is no yes to the others. Looking something up needs no yes: only the
        words to look for are sent.
        """
        chosen = {*route.ask, self.first}
        return (
            who.id in chosen
            or Switch.CLOUD in chosen
            or route.job is Job.SEARCH
            or self.consent is Consent.GIVEN
        )

    async def _ask_to_send(self, turn: Turn, route: Route, who: Expert) -> None:
        async def yes() -> None:
            await self._delegate(turn, [replace(route, ask=(who.id,))], Work.OTHER, agreed=True)

        await self._until_nothing_is_asked()
        question = f"{_about(turn) if turn.late else ''}{instant.may_i_ask(who.spoken)}"
        self._say(turn, question, Source.NOTICE, Tone.NOTE if turn.late else None)
        no = self._leaves(turn, instant.NOT_SENT)
        self._wait_for(_Question(turn, yes, no, ignored=self._gives_up(turn), sends=True))

    def _leaves(self, turn: Turn, text: str) -> Callable[[], Awaitable[None]]:
        """What a no comes to: something is said, and that is all."""

        async def no() -> None:
            self._say(turn, text, Source.INSTANT)
            turn.finish(text, Source.INSTANT)

        return no

    def _wait_for(self, question: _Question) -> None:
        """The next yes or no is about this."""
        self._drop_question()
        later = asyncio.get_running_loop().call_later
        self._question, self._question_expires = question, later(_QUESTION_LIMIT, self._wait_no_longer)
        self._bus.publish(WaitsForYes(True))

    def _wait_no_longer(self) -> None:
        question = self._question
        self._drop_question()
        if question:
            question.ignored()

    def _drop_question(self) -> None:
        """Nobody is going to answer it any more."""
        if question := self._take_question():
            question.dropped()

    def _take_question(self) -> _Question | None:
        question, self._question = self._question, None
        if self._question_expires:
            self._question_expires.cancel()
            self._question_expires = None
        if question:
            self._bus.publish(WaitsForYes(False))
        return question

    async def _settle_question(self, turn: Turn) -> bool:
        """Takes the answer to a question of JARVIS; False if this turn is not one."""
        question = self._take_question()
        if question is None:
            return False
        yes = instant.yes_or_no(turn.user)
        if question.sends and router.switch(instant.tidy(turn.user)) == (Switch.WITHOUT_ASKING,):
            self.consent, yes = Consent.GIVEN, True
        if yes is None:
            question.dropped()
            return False
        self.conversation.forget(turn)
        question.turn.heard = turn.heard
        await (question.yes() if yes else question.no())
        return True

    # What takes hands

    async def _go_about(self, turn: Turn, deed: Deed) -> None:
        """Does what the user wants done, unless they have to be asked first."""
        if deed.leave is Leave.REFUSED:
            self._tell(turn, instant.NOT_ALLOWED)
        elif deed.leave is Leave.ASK:
            self._put(turn, deed)
            no = self._leaves(turn, instant.LEFT_ALONE)
            self._wait_for(_Question(turn, lambda: self._do(turn, deed, True), no))
        else:
            await self._do(turn, deed, False)

    def _goes_with(self, fixed: Instant, text: str) -> Deed | None:
        """「おやすみ」 may be the name of a scene, too: then the lights go out with the reply."""
        if fixed.action not in (Action.REPLY, Action.SLEEP):
            return None
        try:
            deed = self.hands.grasp(text)
        except CannotDo:
            return None
        return deed if deed and deed.leave is Leave.GIVEN and not deed.looks else None

    def _do_quietly(self, turn: Turn, deed: Deed) -> None:
        """Does it without another word, unless it fails."""

        async def work(task: Task) -> None:
            task.began()
            task.acts(True)
            try:
                await self.hands.perform(deed, wish=turn.user, agreed=False)
            except Exception as error:
                self._bus.publish(Problem(f"「{deed.what}」ができませんでした: {error}"))
                raise WorkFailed from error

        self.tasks.submit(deed.what, work)

    async def _do(self, turn: Turn, deed: Deed, agreed: bool, *, wish: str = "") -> None:
        """Does it in the background, so that it can be seen and stopped. Mostly that takes no time.

        `wish`: what it comes from, if not from what the user has said.
        """
        over = asyncio.Event()
        wish = wish or turn.user

        async def work(task: Task) -> None:
            task.began()
            task.acts(not deed.looks)
            try:
                done = await self.hands.perform(deed, wish=wish, agreed=agreed, late=turn.late)
                self._switched = self._switched and done.undo is None
                _note_what_it_was(turn, deed)
                self._tell(turn, done.said)
            except CannotDo as why:
                self._tell(turn, str(why))
            except Exception as error:
                log.exception("%s: failed", deed.what)
                self._bus.publish(Problem(f"「{deed.what}」に失敗しました: {error}"))
                self._tell(turn, instant.DEED_FAILED)
                raise WorkFailed from error
            finally:
                over.set()

        self.tasks.submit(deed.what, work)
        try:
            async with asyncio.timeout(_AT_ONCE):
                await over.wait()
        except TimeoutError:
            self._say(turn, instant.starting(Work.OTHER), Source.INSTANT)

    # What nobody has asked for

    async def suggest(
        self, text: str, deed: Deed | None = None, *, tone: Tone | None = Tone.NOTE, outside: bool = False
    ) -> bool | None:
        """Tells the user something by itself, and offers to do something about it.

        True if they have agreed to that, False if not, and None if they have not said. `outside`: the text holds
        words of others.
        """
        await self._until_nothing_is_asked()
        turn = self.conversation.add(instant.UNASKED)
        turn.private, turn.outside = True, outside
        self._say(turn, f"{text}{deed.question if deed else ''}", Source.NOTICE, tone)
        turn.finish(text, Source.NOTICE)
        if deed is None:
            return None
        self._show_details(turn, deed)
        answer: asyncio.Future[bool | None] = asyncio.get_running_loop().create_future()

        def settle(yes: bool | None) -> None:
            if not answer.done():
                answer.set_result(yes)

        async def yes() -> None:
            settle(True)
            await self._do(turn, deed, True, wish=text)

        async def no() -> None:
            settle(False)
            self._say(turn, instant.LEFT_ALONE, Source.INSTANT)

        self._wait_for(_Question(turn, yes, no, dropped=lambda: settle(None)))
        return await answer

    # What was to be done later

    async def carry_out(self, wish: str, *, agreed: str = "", because: str = instant.ITS_TIME) -> None:
        """Does what the user has wanted for now some time ago.

        `agreed`: they have said yes to what is called so. `because`: why now, for whoever has forgotten it.
        """
        turn = self.conversation.add(wish)
        turn.late = True
        try:
            deed = self.hands.grasp(wish)
            if deed and deed.leave is Leave.REFUSED:
                raise CannotDo(instant.NOT_ALLOWED)
        except CannotDo as why:
            self._tell(turn, instant.not_done(wish, str(why)), Tone.NOTE)
            return
        if deed is None:
            self._set_to_work(turn)
        elif deed.leave is not Leave.ASK or deed.what == agreed:
            self._do_in_time(turn, deed, because)
        else:
            await self._ask_in_time(turn, deed, because)

    def _set_to_work(self, turn: Turn) -> None:
        routes = router.split(turn.user)
        turn.user = routes[0].text or turn.user
        turns = [turn, *(self.conversation.add(route.text) for route in routes[1:])]
        for each, route in zip(turns, routes, strict=True):
            each.late = True
            job = _Job(self, each, self._in_context(each, route, []), False)
            job.acknowledged.set()
            self.tasks.submit(job.route.text, job.work)

    async def _ask_in_time(self, turn: Turn, deed: Deed, because: str) -> None:
        await self._until_nothing_is_asked()
        self._put(turn, deed, because)
        no = self._leaves(turn, instant.LEFT_ALONE)
        ignored = self._gives_up(turn, deed.what)
        self._wait_for(_Question(turn, lambda: self._do(turn, deed, True), no, ignored=ignored))

    async def _until_nothing_is_asked(self) -> None:
        """One question after the other: a yes to one must not be taken for a yes to another."""
        while self._question:
            await asyncio.sleep(_ONE_BY_ONE)

    def _gives_up(self, turn: Turn, what: str = "") -> Callable[[], None]:
        """What happens if nobody was there to say yes. Who has just asked for it knows that they said nothing."""

        def ignored() -> None:
            if turn.late:
                self._tell(turn, instant.not_done(what or turn.user, instant.NO_ANSWER), Tone.NOTE)

        return ignored

    def _do_in_time(self, turn: Turn, deed: Deed, because: str) -> None:
        """Does it in the background. What can be seen where it was done is not said: somebody may be asleep."""

        async def work(task: Task) -> None:
            task.began()
            task.acts(not deed.looks)
            try:
                agreed = deed.leave is Leave.ASK
                done = await self.hands.perform(deed, wish=turn.user, agreed=agreed, late=True)
            except CannotDo as why:
                self._tell(turn, instant.not_done(deed.what, str(why)), Tone.NOTE)
            except Exception as error:
                log.exception("%s: failed", deed.what)
                self._bus.publish(Problem(f"「{deed.what}」に失敗しました: {error}"))
                self._tell(turn, instant.not_done(deed.what), Tone.NOTE)
                raise WorkFailed from error
            else:
                if deed.looks or deed.warns:
                    _note_what_it_was(turn, deed)
                    self._tell(turn, done.said, Tone.NOTE)
                else:
                    self.conversation.forget(turn)
                    self._bus.publish(Aside(f"{because}{done.said}"))

        self.tasks.submit(deed.what, work)

    def _put(self, turn: Turn, deed: Deed, because: str = "") -> None:
        """The question whether to do it, with what there is to see about it.

        `because`: what it comes from, if the user is not thinking of it just now.
        """
        question = deed.question or f"「{deed.what}」をしてもよろしいですか。"
        self._say(turn, f"{because}{question}", Source.NOTICE, Tone.NOTE if because else None)
        self._show_details(turn, deed)

    def _show_details(self, turn: Turn, deed: Deed) -> None:
        for line in deed.details.splitlines():
            self._bus.publish(JarvisSaid(turn.id, line, Source.NOTICE, first=False, code=True))

    async def may_i(self, turn: Turn, deed: Deed, because: str = "") -> bool:
        """Asks the user whether to do it, and waits for the answer."""
        await self._until_nothing_is_asked()
        answer: asyncio.Future[bool] = asyncio.get_running_loop().create_future()

        def settle(yes: bool) -> None:
            if not answer.done():
                answer.set_result(yes)

        async def yes() -> None:
            settle(True)

        async def no() -> None:
            settle(False)

        self._put(turn, deed, because)
        self._wait_for(_Question(turn, yes, no, lambda: settle(False)))
        return await answer

    def _tell(self, turn: Turn, text: str, tone: Tone | None = None) -> None:
        """What came of a deed is the reply."""
        self._say(turn, text, Source.HANDS, tone)
        turn.finish(text, Source.HANDS)

    def _tell_failure(self, turn: Turn, error: Exception) -> None:
        expected = isinstance(error, ModelError)
        log.warning("turn %d: %s: %s", turn.id, type(error).__name__, error, exc_info=not expected)
        problem = f"答えを作れませんでした: {error}（詳しくは data/logs/jarvis.log）"
        match error:
            case NobodyOutside(searching=True):
                said = instant.SEARCH_FAILED
                problem = f"Web で調べられませんでした: {error}"
            case NobodyOutside():
                said = instant.NOBODY_ANSWERED
                problem = f"クラウドの AI が答えませんでした: {error}"
            case ModelMissing():
                said = instant.EXPERT_MISSING
                problem = f"モデル {self._pool.here.name} がありません。「準備と点検」（setup.bat）で入れてください。"
            case ModelUnreachable():
                said = instant.EXPERT_UNREACHABLE
                problem = "Ollama につながりません。Ollama が起動しているか確認してください。"
            case ModelTooSlow():
                said = instant.EXPERT_TOO_SLOW
                problem = ""
            case TooLong():
                said = instant.TOO_LONG
                problem = "いくつかに分けて送ってください。設定の「AI」で、一度に読める長さも変えられます。"
            case _:
                said = instant.EXPERT_FAILED
        if problem:
            self._bus.publish(Problem(problem))
        if turn.late:
            # Nobody is thinking of it just now.
            self._say(turn, instant.not_done(turn.user, said), Source.NOTICE, Tone.NOTE)
        else:
            self._say(turn, said, Source.NOTICE)

    def _say(self, turn: Turn, text: str, source: Source, tone: Tone | None = None) -> None:
        self._bus.publish(JarvisSaid(turn.id, text, source))
        speech = self._mouth.open(urgent=True, on_start=lambda: _note(turn, "first reply"), tone=tone)
        _read(speech, text)

    def _refresh_state(self) -> None:
        errands = tuple(Errand(t.id, t.title, _doing(t), t.who, t.created) for t in self.tasks.active)
        if errands != self._errands:
            self._errands = errands
            self._bus.publish(Errands(errands))
        busy = {errand.doing for errand in errands} - {State.IDLE}
        at_rest = State.LISTENING if self._listening else State.IDLE
        state = next((state for state in _MOST_TELLING if state in busy), at_rest)
        if state is not self.state:
            self.state = state
            self._bus.publish(StateChanged(state))


# If JARVIS does several things at once, this is what is shown.
_MOST_TELLING = (State.GENERATING, State.EXECUTING, State.SEARCHING, State.THINKING)


def _doing(task: Task) -> State:
    if task.status not in (TaskStatus.STARTING, TaskStatus.RUNNING):
        return State.IDLE
    if task.acting:
        return State.EXECUTING
    if task.producing:
        return State.GENERATING
    return State.SEARCHING if task.searching else State.THINKING


class NobodyOutside(ModelError):
    """None of the AI services that were asked gave an answer."""

    def __init__(self, reason: str, *, searching: bool) -> None:
        super().__init__(reason)
        self.searching = searching


class _Job:
    """One question on its way through the experts."""

    def __init__(
        self,
        core: Core,
        turn: Turn,
        route: Route,
        agreed: bool,
        *,
        one_of_many: bool = False,
    ) -> None:
        self.turn = turn
        self.route = route
        # Who has it now.
        self.expert: Expert | None = None
        # The first reply comes before the answer, so the answer waits for this.
        self.acknowledged = asyncio.Event()
        self._core = core
        # The expert here could not answer, and the user has agreed to ask somebody outside.
        self._agreed = agreed
        tone = Tone.NOTE if turn.late else None
        self._answer = _Answer(core, turn, one_of_many=one_of_many or turn.late, tone=tone)
        self._failures: dict[str, ModelError] = {}
        self._waited = False
        # Who has been shown to have the question.
        self._shown: tuple[str, bool] | None = None

    async def work(self, task: Task) -> None:
        notice = asyncio.create_task(self._say_still_working(task))
        outcome = Outcome.STOPPED
        try:
            experts = self._core._pool.everybody(self.route) if self.route.together else []
            if len(experts) > 1 and self._core.consent is not Consent.REFUSED:
                await self._ask_everybody(task, experts)
            else:
                await self._ask_in_turn(task)
            outcome = Outcome.DONE
        except Exception as error:
            outcome = Outcome.FAILED
            await self._after_the_first_reply(task)
            self._core._tell_failure(self.turn, error)
            raise WorkFailed from error
        finally:
            notice.cancel()
            self._answer.close()
            self._tell_the_end(task, outcome)

    def _tell_the_end(self, task: Task, outcome: Outcome) -> None:
        if self.turn.hushed or (outcome is Outcome.DONE and not self._answer.told):
            # In the second case the user has to say first whether somebody outside may be asked.
            return
        seconds = time.perf_counter() - task.created
        answer, asked = self._answer, self.route.text
        self._core._bus.publish(
            ErrandOver(asked, self.route.job, task.who, seconds, outcome, answer.whole, answer.pages)
        )

    async def _ask_in_turn(self, task: Task) -> None:
        """Asks one expert after the other until one has an answer."""
        core = self._core
        left = self._line_up()
        if not any(expert.search for expert in left) and await self._wait_for_search(task):
            left = self._line_up()
        told = ""
        while left:
            expert, left = left[0], left[1:]
            if expert.id != HERE and not core._may_go_out(self.route, expert):
                await self._after_the_first_reply(task)
                await core._ask_to_send(self.turn, self.route, expert)
                return
            if self._failures and not self._is_wanted(expert) and expert.id != told and task.began_already:
                # The user has chosen somebody else and should know who answers.
                await self._after_the_first_reply(task)
                core._say(self.turn, instant.instead(expert.spoken), Source.NOTICE)
                told = expert.id
            try:
                await self._ask(task, expert, replaceable=bool(left))
                return
            except NeedsTheWeb as error:
                log.info("turn %d needs the web: %s", self.turn.id, error)
                self.route = replace(self.route, job=Job.SEARCH)
                left = self._line_up()
            except NeedsTheHands:
                log.info("turn %d takes the hands", self.turn.id)
                self.route = replace(self.route, job=Job.DO)
                left = self._line_up()
            except ModelError as error:
                log.info("turn %d: %s could not answer: %s", self.turn.id, expert.name, error)
                self._failures.setdefault(expert.id, error)
                if self._answer.told:
                    break
                if not left and await self._wait_for_search(task):
                    left = self._line_up()
        raise self._failure()

    async def _wait_for_search(self, task: Task) -> bool:
        """Waits once until somebody can look things up again, if that is soon; False if not."""
        rest = self._core._pool.rest_before_search
        refused = self._core.consent is Consent.REFUSED
        if self.route.job is not Job.SEARCH or refused or self._waited or rest > _WORTH_WAITING:
            return False
        log.info("turn %d waits %.0f s until something can be looked up again", self.turn.id, rest)
        self._waited = True
        task.waits()
        await asyncio.sleep(rest)
        task.goes_on()
        return True

    def _is_wanted(self, expert: Expert) -> bool:
        """Whether this is whom the user named, if anybody."""
        wanted = self.route.ask
        return not wanted or expert.id in wanted or (Switch.CLOUD in wanted and expert.id != HERE)

    def _line_up(self) -> list[Expert]:
        core = self._core
        if self.route.job is Job.DO:
            # What there is at home and on this computer is nobody else's business.
            return [core._pool.here]
        experts = core._pool.line_up(self.route, core.first)
        if self._agreed:
            return [expert for expert in experts if expert.id != HERE]
        if core.consent is Consent.REFUSED:
            # Whoever is named may be asked all the same.
            allowed = [e for e in experts if e.id == HERE or (self.route.ask and self._is_wanted(e))]
            return allowed or [core._pool.here]
        may_choose = core.consent is Consent.GIVEN and core.first == HERE and not self.route.ask
        if may_choose and (core.gpu.taken or core._pool.here.crowded_out or self.route.job is Job.CODE):
            # Nobody has to wait for the GPU, and the services write a long program in seconds.
            return sorted(experts, key=lambda expert: expert.id == HERE)
        return experts

    def _failure(self) -> ModelError:
        """What to tell when nobody has answered. What is wrong on this computer comes first."""
        if here := self._failures.get(HERE):
            return here
        reasons = "、".join(f"{PROVIDERS[id].name}: {plainly(why)}" for id, why in self._failures.items())
        return NobodyOutside(reasons or "誰もいません", searching=self.route.job is Job.SEARCH)

    async def _ask(self, task: Task, expert: Expert, *, replaceable: bool) -> None:
        self.expert = expert
        task.goes_to(expert.name)
        async with self._place_of(expert, task):
            assignment = await self._assignment(expert, task, replaceable)
            answer = expert.answer(assignment, self._delivered(expert, task))
            hands = assignment.abilities.on_request
            if assignment.web or hands:
                answer = unless_it_gives_up(answer, web=assignment.web, hands=hands)
            async with aclosing(answer) as pieces:
                async for piece in pieces:
                    if piece:
                        await self.acknowledged.wait()
                        task.produces()
                        self._answer.add(piece, expert)
            self._answer.complete(expert)
        if not self._answer.told:
            raise ModelError("the answer was empty")

    async def _assignment(self, expert: Expert, task: Task, replaceable: bool = False) -> Assignment:
        core, route = self._core, self.route
        # What was wanted hours ago has nothing to do with what is being talked about now.
        past = [] if self.turn.late else core.conversation.before(self.turn)
        if expert.id != HERE:
            past = [turn for turn in past if not turn.private]
            if route.job is Job.SEARCH:
                # What is only looked up goes out without what was said before, except what it is about
                # and what this service has seen anyway.
                about = past[-1:] if router.leans_on_the_rest(self.turn.user) else []
                past = [turn for turn in past if expert.id in turn.shared or turn in about]
            hide = core.mind.hide
            past = [replace(turn, user=hide(turn.user), reply=hide(turn.reply)) for turn in _latest(past)]
        # Whoever is asked by name is to answer; the others may hand over what takes the web.
        web = route.job is not Job.SEARCH and not route.ask and core.consent is not Consent.REFUSED
        web = web and route.job is not Job.DO and core._pool.rest_before_search <= _WORTH_WAITING
        on_request = bool(core.hands.can) and route.job is not Job.DO and not route.together
        abilities = prompts.Abilities(core.hands.can, core.hands.cannot, on_request)
        wary = any(turn.looked_up or turn.outside for turn in past)
        reach = None
        if route.job is Job.DO:
            wish = f"{route.after}\n{route.text}".strip()
            reach = _Reach(self, task, wish[-_LONGEST_WISH:], wary=wary)
        known = await self._recollect(past, outside=expert.id != HERE)
        return Assignment(self.turn, route.job, tuple(past), web, replaceable, abilities, known, reach)

    async def _recollect(self, past: Sequence[Turn], *, outside: bool) -> Known:
        """What JARVIS has kept in mind and matters for this question."""
        turn, about = self.turn, self.route.text
        if past and router.leans_on_the_rest(about):
            about = f"{past[-1].user}\n{about}"
        # Whoever has the tools can look into the documents, and is not to be told anything by them before.
        may_read = not outside and self.route.job is not Job.DO
        known = await self._core.mind.recollect(about, outside=outside, documents=may_read)
        turn.private |= known.private
        turn.outside |= bool(known.passages)
        return known

    def _place_of(self, expert: Expert, task: Task) -> AbstractAsyncContextManager[None]:
        task.searches(expert.search)
        return self._core.gpu.used_by(task) if expert.id == HERE else nullcontext()

    def _delivered(self, expert: Expert, task: Task) -> Callable[[], None]:
        """What to do once the expert has the question."""

        def delivered() -> None:
            if expert.id != HERE and self._shown != (expert.id, expert.search):
                self._shown = (expert.id, expert.search)
                self._core._bus.publish(Asking(self.turn.id, expert.name, expert.search))
            task.began()

        return delivered

    async def _ask_everybody(self, task: Task, experts: list[Expert]) -> None:
        """Lets several experts answer side by side and puts their answers together."""
        task.goes_to("、".join(expert.name for expert in experts))
        answers: dict[str, str] = {}
        enough = asyncio.Event()

        async def ask(expert: Expert) -> None:
            text = ""
            try:
                async with self._place_of(expert, task):
                    assignment = await self._assignment(expert, task)
                    answer = expert.answer(assignment, self._delivered(expert, task))
                    text = await _whole(answer)
            except ModelError as error:
                self._failures[expert.id] = error
            finally:
                self._core._bus.publish(Opinion(self.turn.id, expert.name, text or instant.NO_OPINION))
            if text:
                answers[expert.spoken] = text
                if len(answers) > 1:
                    enough.set()

        async def wait_for_enough() -> None:
            await enough.wait()
            await asyncio.sleep(_LATE_ANSWER_LIMIT)

        asked = asyncio.gather(*(ask(expert) for expert in experts))
        patience = asyncio.create_task(wait_for_enough())
        try:
            await asyncio.wait(
                (asked, patience), timeout=_ALL_ANSWER_LIMIT, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            asked.cancel()
            patience.cancel()
            await asyncio.gather(asked, patience, return_exceptions=True)
        if not answers:
            raise self._failure() if self._failures else ModelTooSlow("nobody answered in time")
        await self.acknowledged.wait()
        if len(answers) == 1:
            ((who, text),) = answers.items()
            self._answer.add(f"{instant.only_one(who)}\n{text}", None)
            self._answer.complete(None)
            return
        # Whoever is here puts them together; if that fails, one of the others.
        makers = sorted((e for e in experts if e.spoken in answers), key=lambda e: e.id != HERE)
        messages = prompts.for_putting_together(self.turn, answers)
        for number, maker in enumerate(makers, 1):
            try:
                place = self._core.gpu.used_by(task) if maker.id == HERE else nullcontext()
                async with place, aclosing(maker.put_together(messages)) as pieces:
                    async for piece in pieces:
                        if piece:
                            task.produces()
                            self._answer.add(piece, None)
                self._answer.complete(None)
                return
            except ModelError:
                if self._answer.told or number == len(makers):
                    raise

    async def _after_the_first_reply(self, task: Task) -> None:
        """Waits until it has been said that the work has begun, if that is going to be said."""
        if task.began_already:
            await self.acknowledged.wait()

    async def _say_still_working(self, task: Task) -> None:
        await asyncio.sleep(self._core._progress_after)
        # Nor when it is the user who takes long.
        if not task.producing and not task.over and not self._core._question and not self.turn.late:
            self._core._say(self.turn, instant.STILL_WORKING, Source.INSTANT)


class _Reach:
    """The hands of JARVIS, as far as the expert may use them for one request."""

    def __init__(self, job: _Job, task: Task, wish: str, *, wary: bool) -> None:
        self.tools = {tool.name: tool for tool in job._core.hands.tools(wish)}
        self._job = job
        self._task = task
        self._wish = wish
        # The expert has read something that the user did not write. Whatever that says, nothing is done
        # without a yes from now on.
        self._wary = wary
        # What the programs of others have told, by their names
        self._told: dict[str, list[str]] = {}
        self.acted = self.looked = False

    @property
    def surroundings(self) -> str:
        return self._job._core.hands.surroundings(self._wish)

    async def use(self, name: str, filled_in: Mapping[str, Any]) -> str:
        """Does what the expert asks for. What comes back is for the expert to read."""
        log.info("turn %d: the expert wants %s %s", self._job.turn.id, name, dict(filled_in))
        tool, turn = self.tools.get(name), self._job.turn
        if tool is None:
            return f"「{name}」という道具はありません。"
        turn.private, turn.by_hand = True, self._wish
        deed: Deed | str = ""
        try:
            deed = await tool.use(filled_in)
            found = deed if isinstance(deed, str) else await self._do(deed, tool.by)
            self.looked = True
            if tool.by:
                self._told.setdefault(tool.by, []).append(found)
            return found
        except CannotDo as why:
            return f"できませんでした: {why}"
        except Exception as error:
            log.exception("%s failed", name)
            return f"失敗しました: {error}"
        finally:
            foreign = tool.outside or (isinstance(deed, Deed) and deed.outside)
            self._wary |= foreign
            turn.outside |= foreign

    async def _do(self, deed: Deed, by: str) -> str:
        core, turn, agreed = self._job._core, self._job.turn, False
        if deed.leave is Leave.REFUSED:
            self.acted = True
            return "していません。これは、しない設定になっています。"
        harmless = deed.looks and self._may_go_out(deed.sends, by)
        if deed.leave is Leave.ASK or (self._wary and not harmless):
            await self._job._after_the_first_reply(self._task)
            if not (agreed := await core.may_i(turn, deed, _about(turn) if turn.late else "")):
                self.acted = True
                return "していません。持ち主が「はい」と答えませんでした。"
        self._task.acts(not deed.looks)
        try:
            done = await core.hands.perform(deed, wish=turn.user, agreed=agreed, late=turn.late)
        finally:
            self._task.acts(False)
        self.acted |= not deed.looks
        # 「覚えておいて」 and 「忘れて」 are not to leave another trace.
        turn.hushed |= deed.hushed and not deed.looks
        return done.said

    def _may_go_out(self, words: Sequence[str], to: str) -> bool:
        """Whether these were all in what the user has said, or came from there in the first place.

        A page could tell the expert to look up another one, and to put into its address what the user has
        planned for tomorrow.
        """
        known = "\n".join((self._wish, *self._told.get(to, ()))).casefold()
        return all(word.strip().casefold() in known for word in words)


def _latest(past: list[Turn]) -> list[Turn]:
    """The last turns, as many as an AI service takes in without complaint."""
    room: float = _MOST_LETTERS
    kept: list[Turn] = []
    for turn in reversed(past):
        room -= weight(turn.user + turn.reply)
        # The last turn is likely what the question is about, however long it is.
        if room < 0 and kept:
            break
        kept.insert(0, turn)
    return kept


async def _whole(pieces: AsyncGenerator[str]) -> str:
    text = ""
    async with aclosing(pieces):
        async for piece in pieces:
            text += piece
    return text.strip()


class _Answer:
    """An answer on its way to the user, sentence by sentence."""

    def __init__(self, core: Core, turn: Turn, *, one_of_many: bool, tone: Tone | None = None) -> None:
        self.told = False
        self.pages: tuple[tuple[str, str], ...] = ()
        self._core = core
        self._turn = turn
        self._one_of_many = one_of_many
        self._tone = tone
        self._by = ""
        self._splitter = SentenceSplitter()
        self._speech: Speech | None = None
        self._whole = ""
        self._code_mentioned = False

    def add(self, piece: str, expert: Expert | None) -> None:
        self._by = expert.name if expert and expert.id != HERE else ""
        self._whole += piece
        for segment in self._splitter.feed(piece):
            self._tell(segment)

    def complete(self, expert: Expert | None) -> None:
        rest = self._splitter.flush()
        if expert and expert.cut_short and (self.told or rest):
            rest += cut(instant.CUT_SHORT)
        for segment in rest:
            self._tell(segment)
        if expert and expert.search:
            self._turn.looked_up = True
            if expert.pages:
                self.pages = tuple((page.title, page.url) for page in expert.pages)
                self._core._bus.publish(LookedUp(self._turn.id, self.pages))

    def close(self) -> None:
        """Ends the reply, finished or not. What was said stays in the conversation."""
        if self._speech:
            self._speech.close()
        if self.told:
            self._turn.finish(self.whole, Source.EXPERT)

    @property
    def whole(self) -> str:
        """All of it so far, as it is written."""
        return without_label(self._whole).strip()

    def _tell(self, segment: Segment) -> None:
        core, turn = self._core, self._turn
        if self._speech is None:
            self._speech = core._mouth.open(
                urgent=False, on_start=lambda: _note(turn, "answer"), tone=self._tone
            )
            if self._one_of_many or core.conversation.latest is not turn:
                self._tell_which()
        core._bus.publish(
            JarvisSaid(
                turn.id,
                segment.text,
                Source.EXPERT,
                first=not self.told,
                by=self._by,
                code=segment.code,
                new_line=segment.new_line,
            )
        )
        self.told = True
        if not segment.code:
            self._speech.feed(speakable(segment.text))
        elif not self._code_mentioned:
            self._code_mentioned = True
            self._speech.feed(instant.CODE_ON_SCREEN)

    def _tell_which(self) -> None:
        """The conversation has moved on, so say what this is the answer to."""
        which = _about(self._turn)
        self._core._bus.publish(JarvisSaid(self._turn.id, which, Source.EXPERT, by=self._by))
        self.told = True
        assert self._speech
        self._speech.feed(which)


def _about(turn: Turn) -> str:
    """What something is about that comes when the user is thinking of something else."""
    asked = instant.tidy(turn.user).rstrip("。、.,?？!！")
    return f"「{asked}」の件です。" if len(asked) <= 20 else "先ほどのご質問の件です。"


def _note_what_it_was(turn: Turn, deed: Deed) -> None:
    """What the turn has come to be by this deed."""
    turn.private, turn.outside, turn.hushed = not deed.public, deed.outside, deed.hushed
    # What everybody may know can be talked about without the hands.
    turn.by_hand = "" if deed.public else turn.user


def _read(speech: Speech, text: str) -> None:
    """Reads a whole reply aloud, one sentence at a time: the first is made sooner than all of it."""
    code_mentioned = False
    for segment in cut(text):
        if not segment.code:
            speech.feed(speakable(segment.text))
        elif not code_mentioned:
            code_mentioned = True
            speech.feed(instant.CODE_ON_SCREEN)
    speech.close()


def _note(turn: Turn, what: str) -> None:
    """Logs how long the user waited for the first sound of a reply."""
    if what not in turn.waited:
        turn.waited[what] = time.perf_counter() - turn.heard
        log.info("turn %d: %s after %.0f ms", turn.id, what, turn.waited[what] * 1000)
