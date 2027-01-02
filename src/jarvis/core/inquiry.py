"""One question on its way through the experts: who is asked, in which order, and what becomes of it."""

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable, Sequence
from contextlib import AbstractAsyncContextManager, aclosing, nullcontext
from dataclasses import replace
from functools import partial
from itertools import zip_longest
from typing import TYPE_CHECKING

from . import instant, prompts, router
from .calls import Tone
from .cloud import PROVIDERS, plainly
from .conversation import Turn
from .events import Asking, ErrandOver, Opinion, Outcome, PartLookedUp, Source
from .expert import HERE, Assignment, Expert, NeedsTheHands, NeedsTheWeb, unless_it_gives_up, weight
from .instant import Work
from .mind import Known
from .model import Message, ModelError, ModelTooSlow, ModelUnreachable
from .reach import WithinReach
from .reply import Answer
from .router import Consent, Job, Route, Switch
from .tasks import Task, WorkFailed

if TYPE_CHECKING:
    from .core import Core

log = logging.getLogger(__name__)

# How long several AIs may take for the same question, and how long the others may still take once two
# have answered. Whoever has not answered by then is left out.
_ALL_ANSWER_LIMIT = 60.0
_LATE_ANSWER_LIMIT = 10.0
# The free services answer only so much per minute. That is waited for if it takes no longer than this.
_WORTH_WAITING = 30.0
# If Ollama has ended in the middle of its work, it is on its way up again, and that does not take longer.
_COMES_BACK = 30.0
# How much of the conversation an AI service gets to read. The free ones allow only so many words per minute.
_MOST_LETTERS = 3000
# When a question is looked up from several sides, each of them is worth a longer wait, but only once. What is
# not there after all this time is left out of the report.
_WORTH_A_LONG_WAIT = 45.0
_TRIES = 2
_ALL_FOUND_LIMIT = 180.0
# So much of the words that a request goes on with still tells what it is about.
_LONGEST_WISH = 400


class NobodyOutside(ModelError):
    """None of the AI services that were asked gave an answer."""

    def __init__(self, reason: str, *, searching: bool) -> None:
        super().__init__(reason)
        self.searching = searching


class Inquiry:
    """One question on its way through the experts."""

    def __init__(
        self,
        core: "Core",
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
        # How the first reply goes, if several work on it.
        self.opening = ""
        # The first reply comes before the answer, so the answer waits for this.
        self.acknowledged = asyncio.Event()
        self.core = core
        # The expert here could not answer, and the user has agreed to ask somebody outside.
        self._agreed = agreed
        tone = Tone.NOTE if turn.late else None
        self._answer = Answer(
            core.mouth, core.bus, core.conversation, turn, one_of_many=one_of_many or turn.late, tone=tone
        )
        self._failures: dict[str, ModelError] = {}
        # What the answer was made from, if several have worked on it
        self._details: dict[str, str] = {}
        self._waited = False
        # An answer that has broken off is given once more, and only once.
        self._began_anew = False
        self._reach: WithinReach | None = None
        # Who has been shown to have the question.
        self._shown: tuple[str, bool] | None = None

    async def work(self, task: Task) -> None:
        notice = asyncio.create_task(self._say_still_working(task))
        outcome = Outcome.STOPPED
        try:
            sides = self.core.pool.everybody(self.route) if self.route.together else []
            if len(sides) > 1 and self.core.consent is not Consent.REFUSED:
                await self._ask_everybody(task, sides)
            elif len(questions := await self._split(task)) > 1:
                await self._research(task, questions)
            else:
                await self._ask_in_turn(task)
            outcome = Outcome.DONE
        except Exception as error:
            outcome = Outcome.FAILED
            await self.after_the_first_reply(task)
            if self._done and not self._answer.told:
                self.core.say(self.turn, instant.got_so_far(self._done), Source.HANDS)
            self.core.tell_failure(self.turn, error)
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
        answer = "\n\n".join(
            (self._answer.whole, *(f"【{what}】\n{said}" for what, said in self._details.items()))
        )
        asked, pages = self.route.text, self._answer.pages
        self.core.bus.publish(
            ErrandOver(asked, self.route.job, task.who, seconds, outcome, answer.strip(), pages)
        )

    async def _ask_in_turn(self, task: Task) -> None:
        """Asks one expert after the other until one has an answer."""
        core = self.core
        left = self._line_up()
        if not any(expert.search for expert in left) and await self._wait_for_search(task):
            left = self._line_up()
        told = ""
        while left:
            expert, left = left[0], left[1:]
            if expert.id != HERE and not core.may_go_out(self.route, expert):
                await self.after_the_first_reply(task)
                await core.ask_to_send(self.turn, self.route, expert)
                return
            if self._failures and not self._is_wanted(expert) and expert.id != told and task.began_already:
                # The user has chosen somebody else and should know who answers.
                await self.after_the_first_reply(task)
                core.say(self.turn, instant.instead(expert.spoken), Source.NOTICE)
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
                broke_off = isinstance(error, ModelUnreachable) and not self._began_anew and not self._done
                if broke_off and await self._is_worth_another_try(task, expert, left):
                    left = [expert, *left]
                if self._answer.told:
                    # Another model of the same service is behind the same line.
                    left = [other for other in left if other.id == HERE or other.id != expert.id]
                    if not (broke_off and left):
                        break
                    self._answer.begin_anew()
                    self._began_anew = True
                    if left[0].id == HERE or core.may_go_out(self.route, left[0]):
                        core.say(self.turn, instant.ANSWERS_ANEW, Source.NOTICE)
                elif not left and await self._wait_for_search(task):
                    left = self._line_up()
        raise self._failure()

    @property
    def _done(self) -> Sequence[str]:
        """What the expert has done so far, as it would be told."""
        return self._reach.done if self._reach else ()

    async def _is_worth_another_try(self, task: Task, expert: Expert, left: Sequence[Expert]) -> bool:
        """Whether the model here can be asked again after it has broken off. That is waited for, unless somebody
        else can take over at once."""
        core, keeper = self.core, self.core.pool.here.keeper
        if expert.id != HERE or keeper is None or (left and core.may_go_out(self.route, left[0])):
            return False
        self._began_anew = True
        self._answer.pause()
        task.stands_still()
        back = await keeper.back(0)
        if not back and keeper.starts_it:
            await self.after_the_first_reply(task)
            if not self.turn.late:
                core.say(self.turn, instant.STARTS_AGAIN, Source.NOTICE)
            back = await keeper.back(_COMES_BACK)
        if back:
            self._failures.pop(HERE, None)
        return back

    async def _wait_for_search(self, task: Task) -> bool:
        """Waits once until somebody can look things up again, if that is soon; False if not."""
        rest = self.core.pool.rest_before_search
        refused = self.core.consent is Consent.REFUSED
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
        core = self.core
        if self.route.job is Job.DO:
            # What there is at home and on this computer is nobody else's business.
            return [core.pool.here]
        experts = core.pool.line_up(self.route, core.first)
        if self._agreed:
            return [expert for expert in experts if expert.id != HERE]
        if core.consent is Consent.REFUSED:
            # Whoever is named may be asked all the same.
            allowed = [e for e in experts if e.id == HERE or (self.route.ask and self._is_wanted(e))]
            return allowed or [core.pool.here]
        may_choose = core.consent is Consent.GIVEN and core.first == HERE and not self.route.ask
        if may_choose and (core.gpu.taken or core.pool.here.crowded_out or self.route.job is Job.CODE):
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
        core, route = self.core, self.route
        # What one of several says, the others get to read.
        outside = expert.id != HERE or route.together
        past = self._past(expert.id if outside else "")
        # Whoever is asked by name is to answer; the others may hand over what takes the web.
        web = route.job is not Job.SEARCH and not route.ask and core.consent is not Consent.REFUSED
        web = web and route.job is not Job.DO and core.pool.rest_before_search <= _WORTH_WAITING
        on_request = bool(core.hands.can) and route.job is not Job.DO and not route.together
        abilities = prompts.Abilities(core.hands.can, core.hands.cannot, on_request)
        wary = any(turn.looked_up or turn.outside for turn in past)
        reach = None
        if route.job is Job.DO:
            wish = f"{route.after}\n{route.text}".strip()
            reach = self._reach = WithinReach(self, task, wish[-_LONGEST_WISH:], wary=wary)
        known = await self._recollect(past, outside=outside)
        return Assignment(self.turn, route.job, tuple(past), web, replaceable, abilities, known, reach)

    def _past(self, outside: str) -> list[Turn]:
        """What was said before, as far as it matters, and as far as this AI service may know it."""
        # What was wanted hours ago has nothing to do with what is being talked about now.
        past = [] if self.turn.late else self.core.conversation.before(self.turn)
        if not outside:
            return past
        past = [turn for turn in past if not turn.private]
        if self.route.job is Job.SEARCH:
            # What is only looked up goes out without what was said before, except what it is about
            # and what this service has seen anyway.
            about = past[-1:] if router.leans_on_the_rest(self.turn.user) else []
            past = [turn for turn in past if outside in turn.shared or turn in about]
        hide = self.core.mind.hide
        return [replace(turn, user=hide(turn.user), reply=hide(turn.reply)) for turn in _latest(past)]

    async def _recollect(self, past: Sequence[Turn], *, outside: bool) -> Known:
        """What JARVIS has kept in mind and matters for this question."""
        turn, about = self.turn, self.route.text
        if past and router.leans_on_the_rest(about):
            about = f"{past[-1].user}\n{about}"
        # Whoever has the tools can look into the documents, and is not to be told anything by them before.
        may_read = not outside and self.route.job is not Job.DO
        known = await self.core.mind.recollect(about, outside=outside, documents=may_read)
        turn.private |= known.private
        turn.outside |= bool(known.passages)
        return known

    def _place_of(self, expert: Expert, task: Task) -> AbstractAsyncContextManager[None]:
        task.searches(expert.search)
        return self.core.gpu.used_by(task) if expert.id == HERE else nullcontext()

    def _delivered(self, expert: Expert, task: Task) -> Callable[[], None]:
        """What to do once the expert has the question."""

        def delivered() -> None:
            if expert.id != HERE and self._shown != (expert.id, expert.search):
                self._shown = (expert.id, expert.search)
                self.core.bus.publish(Asking(self.turn.id, expert.name, expert.search))
            if expert.id != HERE:
                self.turn.shared.add(expert.id)
            task.began()

        return delivered

    async def _ask_everybody(self, task: Task, sides: Sequence[Sequence[Expert]]) -> None:
        """Lets one expert from each side answer and puts their answers together.

        If they are to talk it over, each of them reads what the others say before, and thinks again.
        """
        self.opening = instant.TALKING_IT_OVER if self.route.thorough else instant.ASKING_EVERYBODY
        mates = {side[0]: side for side in sides}
        task.goes_to("、".join(expert.name for expert in mates))
        asked: dict[Expert, tuple[Expert, Assignment]] = {}

        async def first(expert: Expert) -> str:
            async def ask(mate: Expert) -> str:
                async with self._place_of(mate, task):
                    asked[expert] = mate, await self._assignment(mate, task)
                    return await _whole(mate.answer(asked[expert][1], self._delivered(mate, task)))

            return await _first_who_can(mates[expert], ask)

        async def again(expert: Expert) -> str:
            others = {other.spoken: said for other, said in answers.items() if other is not expert}
            mate, given = asked[expert]
            own = answers[expert]
            messages = prompts.for_second_thoughts(self.turn, given.past, given.known, own, others)
            async with self._place_of(mate, task):
                return await _whole(mate.work_on(messages, self.route.job))

        answers = await self._side_by_side(list(mates), first)
        if not answers:
            raise self._failure() if self._failures else ModelTooSlow("nobody answered in time")
        if self.route.thorough and len(answers) > 1:
            answers |= await self._side_by_side(list(answers), again, reconsidered=True)
        await self.acknowledged.wait()
        if len(answers) == 1:
            ((expert, text),) = answers.items()
            self._answer.add(f"{instant.only_one(expert.spoken)}\n{text}", None)
            self._answer.complete(None)
            return
        self._details = {f"{expert.name} の答え": text for expert, text in answers.items()}
        given = {expert.spoken: text for expert, text in answers.items()}
        # Whoever is here puts them together; if that fails, one of the others.
        makers = sorted((asked[expert][0] for expert in answers), key=lambda maker: maker.id != HERE)
        await self._report(
            task, makers, lambda known: prompts.for_putting_together(self.turn, given, known.manner)
        )
        task.goes_to("、".join(expert.name for expert in answers))

    async def _side_by_side(
        self,
        experts: Sequence[Expert],
        ask: Callable[[Expert], Awaitable[str]],
        *,
        reconsidered: bool = False,
    ) -> dict[Expert, str]:
        """What these experts say, all asked at the same time. Nobody waits long for the last of them.

        `reconsidered`: each of them has answered already. If there is nothing new, that stands.
        """
        answers: dict[Expert, str] = {}
        enough = asyncio.Event()

        async def hear(expert: Expert) -> None:
            text = ""
            try:
                text = await ask(expert)
            except ModelError as error:
                self._failures[expert.id] = error
            finally:
                if text or not reconsidered:
                    said = Opinion(self.turn.id, expert.name, text or instant.NO_OPINION, reconsidered)
                    self.core.bus.publish(said)
            if text:
                answers[expert] = text
                if len(answers) > 1:
                    enough.set()

        async def wait_for_enough() -> None:
            await enough.wait()
            await asyncio.sleep(_LATE_ANSWER_LIMIT)

        asked = asyncio.gather(*(hear(expert) for expert in experts))
        patience = asyncio.create_task(wait_for_enough())
        try:
            await asyncio.wait(
                (asked, patience), timeout=_ALL_ANSWER_LIMIT, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            asked.cancel()
            patience.cancel()
            await asyncio.gather(asked, patience, return_exceptions=True)
        return answers

    async def _report(
        self, task: Task, makers: Sequence[Expert], messages: Callable[[Known], list[Message]]
    ) -> None:
        """One answer made from what several have found, by the first of these experts who can.

        `messages`: what to ask for, given what this expert may know about the user.
        """
        for number, maker in enumerate(makers, 1):
            task.goes_to(maker.name)
            try:
                outside = maker.id != HERE
                known = await self.core.mind.recollect(self.route.text, outside=outside, documents=False)
                report = maker.work_on(messages(known), Job.WRITE, self._delivered(maker, task))
                async with self._place_of(maker, task), aclosing(report) as pieces:
                    async for piece in pieces:
                        if piece:
                            task.produces()
                            self._answer.add(piece, None)
                self._answer.complete(None)
                return
            except ModelError as error:
                log.info("turn %d: %s could not put it together: %s", self.turn.id, maker.name, error)
                if self._answer.told or number == len(makers):
                    raise

    async def _split(self, task: Task) -> list[str]:
        """What to look up for a question that is worth more than one search. Fewer than two: one will do."""
        able = [expert for expert in self._line_up() if expert.search]
        enough_left = self.core.pool.usage.requests_left > prompts.MOST_PARTS
        if not (self.route.thorough and self.route.job is Job.SEARCH and able and enough_left):
            return []
        self.opening = instant.starting(Work.RESEARCH)
        # All that the questions say goes out, so whoever words them is told only what may.
        past = self._past(able[0].id)
        known = await self._recollect(past, outside=True)
        messages = prompts.for_splitting(self.turn, past, known)

        async def ask(helper: Expert) -> list[str]:
            task.goes_to(helper.name)
            async with self._place_of(helper, task):
                plan = await _whole(helper.work_on(messages, Job.TALK, self._delivered(helper, task)))
            if questions := prompts.questions_in(plan):
                return questions
            raise ModelError(f"no questions: {plan[:80]}")

        try:
            return await _first_who_can(self._helpers(), ask)
        except ModelError:
            return []

    def _helpers(self) -> list[Expert]:
        """Who can help with what is looked up, besides looking it up, the best first."""
        pool = self.core.pool
        helpers = pool.helpers(anybody=self.core.consent is Consent.GIVEN)
        if self.core.gpu.taken or pool.here.crowded_out:
            return sorted(helpers, key=lambda helper: helper.id == HERE)
        return helpers

    async def _research(self, task: Task, questions: Sequence[str]) -> None:
        """Has the parts of a question looked up side by side, and makes one report of what is found."""
        task.goes_to("")
        task.searches(True)
        found: dict[str, PartLookedUp] = {}
        try:
            async with asyncio.timeout(_ALL_FOUND_LIMIT), asyncio.TaskGroup() as group:
                for number, question in enumerate(questions):
                    group.create_task(self._look_up(task, number, question, found))
        except TimeoutError:
            for question in questions:
                if question not in found:
                    self.core.bus.publish(PartLookedUp(self.turn.id, question))
        log.info("turn %d: %d of %d parts were found", self.turn.id, len(found), len(questions))
        if not found:
            raise self._failure()
        self._details = {question: found[question].text for question in questions if question in found}
        self._answer.rests_on(_mixed([found[question].pages for question in self._details]))
        await self.acknowledged.wait()
        given = {question: self._details.get(question, "") for question in questions}
        try:
            await self._report(
                task, self._helpers(), lambda known: prompts.for_a_report(self.turn, given, known.manner)
            )
        except ModelError:
            if self._answer.told:
                raise
            self._answer.add(instant.NOT_PUT_TOGETHER, None)
            self._answer.complete(None)
        task.goes_to("、".join(dict.fromkeys((*(one.who for one in found.values()), task.who))))

    async def _look_up(self, whole: Task, number: int, question: str, found: dict[str, PartLookedUp]) -> None:
        """Has one part of a question looked up. If everybody who can has to rest, that is waited for."""
        core, turn = self.core, self.turn
        messages = prompts.for_a_part(question, turn)
        with core.tasks.part(whole, question) as part:
            for tried in range(_TRIES):
                if tried:
                    rest = core.pool.rest_before_search
                    if rest > _WORTH_A_LONG_WAIT:
                        break
                    part.goes_to("")
                    await asyncio.sleep(rest)
                for expert in self._searchers(number):
                    part.goes_to(expert.name)
                    part.searches(True)
                    delivered = partial(core.bus.publish, Asking(turn.id, expert.name, True, question))
                    try:
                        text = await _whole(expert.work_on(messages, Job.SEARCH, delivered))
                    except ModelError as error:
                        self._failures.setdefault(expert.id, error)
                        continue
                    if text:
                        pages = tuple((page.title, page.url) for page in expert.pages)
                        found[question] = PartLookedUp(turn.id, question, expert.name, text, pages)
                        core.bus.publish(found[question])
                        return
        core.bus.publish(PartLookedUp(turn.id, question))

    def _searchers(self, number: int) -> list[Expert]:
        """Who looks up this part of a question, the best first. The models of one service take turns with the
        parts, because each of them may be asked only so much."""
        able = [expert for expert in self._line_up() if expert.search]
        mates = [expert for expert in able if expert.id == able[0].id]
        first = number % len(mates) if mates else 0
        return [*mates[first:], *mates[:first], *(expert for expert in able if expert not in mates)]

    async def after_the_first_reply(self, task: Task) -> None:
        """Waits until it has been said that the work has begun, if that is going to be said."""
        if task.began_already:
            await self.acknowledged.wait()

    async def _say_still_working(self, task: Task) -> None:
        await asyncio.sleep(self.core.progress_after)
        # Nor when it is the user who takes long.
        if not task.producing and not task.over and not self.core.asks and not self.turn.late:
            self.core.say(self.turn, instant.STILL_WORKING, Source.INSTANT)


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


def _mixed(pages: Iterable[Iterable[tuple[str, str]]]) -> list[tuple[str, str]]:
    """The first page of each, then the second of each, and so on, but none of them twice: only so many are shown."""
    addresses: dict[str, tuple[str, str]] = {}
    for group in zip_longest(*pages):
        for page in group:
            if page:
                addresses.setdefault(page[1], page)
    return list(addresses.values())


async def _first_who_can[T](experts: Sequence[Expert], ask: Callable[[Expert], Awaitable[T]]) -> T:
    """What the first of these experts comes up with who does not fail."""
    *others, last = experts
    for expert in others:
        try:
            return await ask(expert)
        except ModelError as error:
            log.info("%s could not do it: %s", expert.name, error)
    return await ask(last)


async def _whole(pieces: AsyncGenerator[str]) -> str:
    text = ""
    async with aclosing(pieces):
        async for piece in pieces:
            text += piece
    return text.strip()
