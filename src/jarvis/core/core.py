"""JARVIS CORE: takes what the user says and decides who answers.

Fixed replies come first, then the quick model for small talk. Everything
else goes to the experts as a background task, so the conversation can go on
meanwhile: the router says what a request takes, the pool who can do it, and
an `Inquiry` sees to it that somebody does.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace

from . import instant, router
from .calls import Calls, Tone
from .conversation import Conversation, Turn
from .events import (
    Aside,
    Errand,
    Errands,
    EventBus,
    JarvisSaid,
    Preferred,
    Problem,
    Source,
    State,
    StateChanged,
    UserSaid,
    Waited,
    WaitsForYes,
)
from .expert import HERE, Expert
from .hands import CannotDo, Deed, Hands, Leave, NoHands
from .inquiry import Inquiry, NobodyOutside
from .instant import Action, Instant, Work
from .mind import Mind, NoMind
from .model import ModelError, ModelMissing, ModelTooSlow, ModelUnreachable, TooLong
from .pool import Pool
from .quick import QuickAI
from .reply import Mouth, about, note, read
from .router import Consent, Job, Route, Switch
from .tasks import Slots, Task, TaskManager, TaskStatus, WorkFailed

log = logging.getLogger(__name__)

# How long the first reply may wait for the news that the work has begun.
_START_LIMIT = 3.0
# A question that JARVIS asked longer ago than this is no longer waiting for an answer.
_QUESTION_LIMIT = 60.0
# What is done within this time needs no announcement: the user hears at once that it is done.
_AT_ONCE = 1.5
# So often it is looked whether another question can be asked.
_ONE_BY_ONE = 0.5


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
        self.pool = pool
        self.mouth = mouth
        self.bus = bus
        self.progress_after = progress_after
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
        self.bus.publish(Preferred(who))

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
            self.bus.publish(UserSaid(turn.id, text, by_voice))
            with self.mouth.hold():
                try:
                    await self._answer(turn)
                except Exception as error:
                    self.tell_failure(turn, error)

    async def _answer(self, turn: Turn) -> None:
        if reaction := self.calls.take(instant.tidy(turn.user)):
            self.conversation.forget(turn)
            if reaction.said:
                self.say(turn, reaction.said, Source.INSTANT)
            return
        asked = self.conversation.answers_a_question(turn)
        fixed = instant.match(turn.user)
        nods = fixed is not None and fixed.action is Action.NOD
        if nods and turn.by_voice and self.mouth.talking and not asked and not self._question:
            # Somebody who says 「へえ」 wants to hear the rest.
            self.conversation.forget(turn)
            return
        interrupted = self.mouth.interrupt()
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
            await self._goabout(turn, deed)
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
                self.say(turn, reply, Source.QUICK)
                turn.finish(reply, Source.QUICK)
                return
        past = self.conversation.before(turn)
        routes = [self._in_context(turn, route, past) for route in routes]
        await self._delegate(turn, routes, work or Work.CHAT)

    def announce(self, text: str, tone: Tone | None = None) -> None:
        """Says something that is not a reply."""
        self.bus.publish(JarvisSaid(0, text, Source.NOTICE))
        read(self.mouth.open(urgent=False, on_start=lambda: None, tone=tone), text)

    def attend(self, called: float) -> None:
        """Stops talking and asks what the user wants. `called` is when they clapped."""

        if self.calls.hush():
            # They only want it to stop.
            return

        def begun() -> None:
            self.bus.publish(Waited("claps", Source.INSTANT, True, time.perf_counter() - called))

        self.mouth.interrupt()
        self.bus.publish(JarvisSaid(0, instant.CALLED, Source.INSTANT))
        read(self.mouth.open(urgent=True, on_start=begun), instant.CALLED)

    async def stop(self) -> bool:
        """Falls silent and drops all work; False if there was nothing to stop. If it rings, only that ends."""
        called = self.calls.now is not None
        if self.calls.hush():
            # That is what is to stop, and not the work.
            return True
        speaking = self.mouth.interrupt() or called
        self.mouth.stop()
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
        self.say(turn, text, Source.INSTANT)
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
                    self.bus.publish(Problem(missing))
                else:
                    self.consent = Consent.GIVEN
            case _ if missing := self.prefer(who):
                said = instant.NOBODY_OUTSIDE
                self.bus.publish(Problem(missing))
            case Switch.LOCAL | Switch.CLOUD:
                pass
            case _:
                said = instant.switched(self.pool.spoken(who))
        self.say(turn, said, Source.INSTANT)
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
        return self.pool.missing(who)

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
            Inquiry(self, t, r, agreed, one_of_many=len(routes) > 1)
            for t, r in zip(turns, routes, strict=True)
        ]
        tasks = [self.tasks.submit(job.route.text, job.work) for job in jobs]
        starts = await asyncio.gather(*(task.outcome_of_start(_START_LIMIT) for task in tasks))
        if TaskStatus.RUNNING in starts:
            self.say(turn, self._starting(jobs, work), Source.INSTANT)
        elif TaskStatus.QUEUED in starts:
            search = all(job.route.job is Job.SEARCH for job in jobs)
            self.say(turn, instant.SEARCH_QUEUED if search else instant.QUEUED, Source.INSTANT)
        for job in jobs:
            job.acknowledged.set()

    def _starting(self, jobs: list[Inquiry], work: Work) -> str:
        """What to say now that the work has begun: who does it is known by now."""
        if len(jobs) > 1:
            return instant.SHARED_OUT
        expert, wanted = jobs[0].expert, jobs[0].route.ask
        if jobs[0].opening or expert is None:
            return jobs[0].opening
        if expert.search:
            if wanted and expert.id not in wanted and Switch.CLOUD not in wanted:
                return instant.looks_up_instead(self.pool.spoken(wanted[0]), expert.spoken)
            return instant.starting(Work.SEARCH)
        if not wanted or expert.id == HERE:
            absent = wanted and HERE not in wanted
            return instant.not_there(self.pool.spoken(wanted[0])) if absent else instant.starting(work)
        return instant.i_ask(expert.spoken)

    def _tell_who_is_missing(self, routes: list[Route]) -> None:
        """What the user could do about it is only shown, not said."""
        for route in routes:
            missing = next((why for who in route.ask if (why := self.missing(who))), "")
            if not missing and route.job is Job.SEARCH and self.consent is not Consent.REFUSED:
                missing = self.pool.missing_search() if not self._hinted else ""
                self._hinted = True
            if missing:
                self.bus.publish(Problem(missing))

    def may_go_out(self, route: Route, who: Expert) -> bool:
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

    async def ask_to_send(self, turn: Turn, route: Route, who: Expert) -> None:
        async def yes() -> None:
            await self._delegate(turn, [replace(route, ask=(who.id,))], Work.OTHER, agreed=True)

        await self._until_nothing_is_asked()
        question = f"{about(turn) if turn.late else ''}{instant.may_i_ask(who.spoken)}"
        self.say(turn, question, Source.NOTICE, Tone.NOTE if turn.late else None)
        no = self._leaves(turn, instant.NOT_SENT)
        self._wait_for(_Question(turn, yes, no, ignored=self._gives_up(turn), sends=True))

    def _leaves(self, turn: Turn, text: str) -> Callable[[], Awaitable[None]]:
        """What a no comes to: something is said, and that is all."""

        async def no() -> None:
            self.say(turn, text, Source.INSTANT)
            turn.finish(text, Source.INSTANT)

        return no

    def _wait_for(self, question: _Question) -> None:
        """The next yes or no is about this."""
        self._drop_question()
        later = asyncio.get_running_loop().call_later
        self._question, self._question_expires = question, later(_QUESTION_LIMIT, self._wait_no_longer)
        self.bus.publish(WaitsForYes(True))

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
            self.bus.publish(WaitsForYes(False))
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

    async def _goabout(self, turn: Turn, deed: Deed) -> None:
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
                self.bus.publish(Problem(f"「{deed.what}」ができませんでした: {error}"))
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
                self.bus.publish(Problem(f"「{deed.what}」に失敗しました: {error}"))
                self._tell(turn, instant.DEED_FAILED)
                raise WorkFailed from error
            finally:
                over.set()

        self.tasks.submit(deed.what, work)
        try:
            async with asyncio.timeout(_AT_ONCE):
                await over.wait()
        except TimeoutError:
            self.say(turn, instant.starting(Work.OTHER), Source.INSTANT)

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
        self.say(turn, f"{text}{deed.question if deed else ''}", Source.NOTICE, tone)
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
            self.say(turn, instant.LEFT_ALONE, Source.INSTANT)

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
            job = Inquiry(self, each, self._in_context(each, route, []), False)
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
                self.bus.publish(Problem(f"「{deed.what}」に失敗しました: {error}"))
                self._tell(turn, instant.not_done(deed.what), Tone.NOTE)
                raise WorkFailed from error
            else:
                if deed.looks or deed.warns:
                    _note_what_it_was(turn, deed)
                    self._tell(turn, done.said, Tone.NOTE)
                else:
                    self.conversation.forget(turn)
                    self.bus.publish(Aside(f"{because}{done.said}"))

        self.tasks.submit(deed.what, work)

    def _put(self, turn: Turn, deed: Deed, because: str = "") -> None:
        """The question whether to do it, with what there is to see about it.

        `because`: what it comes from, if the user is not thinking of it just now.
        """
        question = deed.question or f"「{deed.what}」をしてもよろしいですか。"
        self.say(turn, f"{because}{question}", Source.NOTICE, Tone.NOTE if because else None)
        self._show_details(turn, deed)

    def _show_details(self, turn: Turn, deed: Deed) -> None:
        for line in deed.details.splitlines():
            self.bus.publish(JarvisSaid(turn.id, line, Source.NOTICE, first=False, code=True))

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
        self.say(turn, text, Source.HANDS, tone)
        turn.finish(text, Source.HANDS)

    def tell_failure(self, turn: Turn, error: Exception) -> None:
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
                problem = f"モデル {self.pool.here.name} がありません。「準備と点検」（setup.bat）で入れてください。"
            case ModelUnreachable():
                said = instant.EXPERT_UNREACHABLE
                problem = (
                    "Ollama が動いていません。JARVIS が起動し直します。"
                    "しばらくしても直らないときは、「準備と点検」で調べてください。"
                )
            case ModelTooSlow():
                said = instant.EXPERT_TOO_SLOW
                problem = ""
            case TooLong():
                said = instant.TOO_LONG
                problem = "いくつかに分けて送ってください。設定の「AI」で、一度に読める長さも変えられます。"
            case _:
                said = instant.EXPERT_FAILED
        if problem:
            self.bus.publish(Problem(problem))
        if turn.late:
            # Nobody is thinking of it just now.
            self.say(turn, instant.not_done(turn.user, said), Source.NOTICE, Tone.NOTE)
        else:
            self.say(turn, said, Source.NOTICE)

    def say(self, turn: Turn, text: str, source: Source, tone: Tone | None = None) -> None:
        self.bus.publish(JarvisSaid(turn.id, text, source))
        begun = lambda: note(self.bus, turn, "first reply", source)  # noqa: E731
        speech = self.mouth.open(urgent=True, on_start=begun, tone=tone)
        read(speech, text)

    def _refresh_state(self) -> None:
        errands = tuple(
            Errand(task.id, task.title, _doing(task), task.who, task.created, part=task is not whole)
            for whole in self.tasks.active
            for task in (whole, *whole.parts)
        )
        if errands != self._errands:
            self._errands = errands
            self.bus.publish(Errands(errands))
        busy = {errand.doing for errand in errands} - {State.IDLE}
        at_rest = State.LISTENING if self._listening else State.IDLE
        state = next((state for state in _MOST_TELLING if state in busy), at_rest)
        if state is not self.state:
            self.state = state
            self.bus.publish(StateChanged(state))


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


def _note_what_it_was(turn: Turn, deed: Deed) -> None:
    """What the turn has come to be by this deed."""
    turn.private, turn.outside, turn.hushed = not deed.public, deed.outside, deed.hushed
    # What everybody may know can be talked about without the hands.
    turn.by_hand = "" if deed.public else turn.user
