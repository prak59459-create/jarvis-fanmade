"""The experts: whoever does the real thinking, on the GPU here or on the internet."""

import asyncio
import json
import logging
import math
import re
import time
from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Any, Protocol

from . import claims, prompts
from .cloud import WebPage
from .conversation import Turn
from .hands import Tool
from .mind import Known
from .model import Message, Model, ModelError, ModelTooSlow
from .router import Job
from .text import BracketFilter

log = logging.getLogger(__name__)

HERE = "local"


class NeedsTheWeb(ModelError):
    """The expert can't know this; somebody has to look it up."""


class NeedsTheHands(ModelError):
    """Something is to be done, or to be looked at, and the expert has not got the tools for it."""


class Reach(Protocol):
    """What the expert can do for one request besides talking."""

    @property
    def tools(self) -> Mapping[str, Tool]: ...

    @property
    def surroundings(self) -> str:
        """How everything is just now that the tools can reach."""
        ...

    @property
    def acted(self) -> bool:
        """Whether anything was done so far. To look at something does not count; to be told not to does."""
        ...

    @property
    def looked(self) -> bool:
        """Whether anything was looked at so far."""
        ...

    async def use(self, name: str, filled_in: Mapping[str, Any]) -> str:
        """Has it done; what comes back is what the expert gets to read."""
        ...


@dataclass(frozen=True)
class Assignment:
    """One question for an expert."""

    turn: Turn
    job: Job
    # What was said before, as far as this expert may know it.
    past: tuple[Turn, ...] = ()
    # Whether somebody else can look it up on the web if the expert says that it takes that.
    web: bool = False
    # Whether somebody else can take over if it takes too long.
    replaceable: bool = False
    abilities: prompts.Abilities = field(default_factory=prompts.Abilities)
    # What JARVIS has kept in mind, as far as this expert may know it.
    known: Known = field(default_factory=Known)
    # The hands of JARVIS, if it takes them.
    reach: Reach | None = None


class Expert(Protocol):
    """Somebody who can answer a question."""

    @property
    def id(self) -> str:
        """Who it is: HERE or a service on the internet."""
        ...

    @property
    def name(self) -> str:
        """The name to show, and..."""
        ...

    @property
    def spoken(self) -> str:
        """...the same as it is said."""
        ...

    @property
    def search(self) -> bool:
        """Whether it looks things up before it answers."""
        ...

    @property
    def pages(self) -> list[WebPage]:
        """What the last answer is based on, if it was looked up."""
        ...

    @property
    def cut_short(self) -> bool:
        """Whether the last answer ended only because it had reached the limit of its length."""
        ...

    def answer(self, task: Assignment, on_delivered: Callable[[], None]) -> AsyncGenerator[str]:
        """The answer piece by piece. An empty piece only says that the expert is at work."""
        ...

    def work_on(
        self,
        messages: Sequence[Message],
        job: Job = Job.WRITE,
        on_delivered: Callable[[], None] = lambda: None,
    ) -> AsyncGenerator[str]:
        """The answer to a request that is worded already, such as to put together what several have found."""
        ...


class Keeper(Protocol):
    """Whoever looks after the program in which the model here runs."""

    @property
    def starts_it(self) -> bool:
        """Whether the program is started again if it has ended."""
        ...

    async def back(self, within: float) -> bool:
        """After the model has broken off: whether it can be asked again, now or within so many seconds."""
        ...


class LocalExpert:
    """The big model on the GPU of this computer."""

    id = HERE
    spoken = "手元のモデル"
    search = False

    def __init__(
        self,
        model: Model,
        *,
        max_tokens: int,
        timeout: float,
        patience: float = 30.0,
        context: int = 8192,
    ) -> None:
        self.model = model
        # Set when other programs have left too little room on the GPU, so that part of the model is on the CPU.
        self.crowded_out = False
        self.keeper: Keeper | None = None
        self.pages: list[WebPage] = []
        self._max_tokens = max_tokens
        self._timeout = timeout
        self._patience = patience
        # How much the model can keep in mind at once
        self._context = context

    @property
    def name(self) -> str:
        return self.model.name

    @property
    def cut_short(self) -> bool:
        return self.model.cut_short

    async def answer(self, task: Assignment, on_delivered: Callable[[], None]) -> AsyncGenerator[str]:
        # Answered at once, sums go wrong: either it thinks first, or it notes down how it gets there.
        think = task.job is Job.REASON and await self.model.thinks()
        notes = task.job is Job.REASON and not think
        messages = prompts.for_expert_here(
            task.turn,
            task.past,
            web=task.web,
            notes=notes,
            abilities=task.abilities,
            known=task.known,
            surroundings=task.reach.surroundings if task.reach else None,
        )
        if task.reach:
            pieces = self._with_hands(messages, task.turn.user, task.reach, on_delivered)
        else:
            pieces = self.model.stream(
                messages,
                # Thoughts count as part of the answer.
                max_tokens=longest(task.job, self._max_tokens) + (_THOUGHTS if think else 0),
                think=think,
                on_delivered=on_delivered,
            )
        if notes:
            pieces = _after_the_notes(pieces)
        start = self._patience if task.replaceable else math.inf
        clock = BracketFilter(prompts.CLOCK, "（）")
        async with aclosing(in_time(pieces, self._timeout, start)) as timed:
            async for piece in timed:
                yield clock.without(piece)
        if rest := clock.rest():
            yield rest

    async def _with_hands(
        self, messages: list[Message], wish: str, reach: Reach, on_delivered: Callable[[], None]
    ) -> AsyncGenerator[str]:
        """Lets the model ask for tools until it has nothing left to do but to answer."""
        reminded = False
        wants_a_deed = claims.wants_a_deed(wish)
        tools = list(reach.tools.values())
        room = self._context - self._max_tokens - weight(json.dumps([_words_of(tool) for tool in tools]))
        for left in reversed(range(_MOST_STEPS)):
            said = ""
            # Until something was really done, or looked at, nobody hears that it was.
            doubtful = not reach.acted and (wants_a_deed or not reach.looked)
            doubt = claims.Doubt(deeds=wants_a_deed, looked=reach.looked) if doubtful else None
            if not left:
                # There is nothing to do any more but to say how far it has got.
                tools, messages = [], [*messages, {"role": "user", "content": prompts.TELL_NOW}]
            pieces = self.model.stream(
                within(messages, room),
                max_tokens=self._max_tokens,
                tools=tools,
                on_delivered=on_delivered,
            )
            async with aclosing(pieces):
                async for piece in pieces:
                    said += piece
                    yield doubt.through(piece) if doubt else piece
            if doubt:
                yield doubt.rest()
            calls = self.model.calls
            if doubt and doubt.claims:
                if calls:
                    yield doubt.announced()
                elif reminded or not left:
                    yield NOTHING_DONE if wants_a_deed else NOTHING_FOUND
                    return
                else:
                    log.info("the expert only says so: %s", said)
                    reminded = True
                    messages = [
                        *messages,
                        {"role": "assistant", "content": said},
                        {"role": "user", "content": prompts.NOTHING_DONE_YET},
                    ]
                    continue
            if not calls:
                return
            asked = [{"function": {"name": call.name, "arguments": dict(call.filled_in)}} for call in calls]
            messages = [*messages, {"role": "assistant", "content": said, "tool_calls": asked}]
            for call in calls:
                found = await reach.use(call.name, call.filled_in)
                messages.append({"role": "tool", "tool_name": call.name, "content": found})
                yield ""

    async def work_on(
        self,
        messages: Sequence[Message],
        job: Job = Job.WRITE,
        on_delivered: Callable[[], None] = lambda: None,
    ) -> AsyncGenerator[str]:
        pieces = self.model.stream(
            messages, max_tokens=longest(job, self._max_tokens), on_delivered=on_delivered
        )
        async with aclosing(in_time(pieces, self._timeout)) as timed:
            async for piece in timed:
                yield piece


_THOUGHTS = 2000
NOTHING_DONE = "すみません。うまく操作できませんでした。何をどうするか、もう一度言ってください。"
NOTHING_FOUND = "すみません。うまく調べられませんでした。何を知りたいか、もう一度言ってください。"
# How often the model may go on after it has read what its tools have found.
_MOST_STEPS = 10
# So much of an old finding stays when there is no more room for all of it.
_STAYS = 200


def weight(text: str) -> float:
    """About how many tokens a text takes. The models read some three Latin letters at a time, but one Japanese."""
    return sum(1 if letter > "\u2fff" else 0.35 for letter in text)


def _words_of(tool: Tool) -> list[object]:
    return [tool.name, tool.about, dict(tool.takes)]


def within(messages: Sequence[Message], room: float) -> list[Message]:
    """The same, with what the tools have found cut down, the oldest first, until all of it fits in."""
    left = room - sum(weight(json.dumps(message, ensure_ascii=False)) for message in messages)
    fitting = list(messages)
    for at, message in enumerate(messages[:-1]):
        if left >= 0:
            break
        content = str(message["content"])
        if message["role"] == "tool" and len(content) > _STAYS:
            fitting[at] = {**message, "content": f"{content[:_STAYS]}…（長いので省きました）"}
            left += weight(content[_STAYS:])
    return fitting


def longest(job: Job, usual: int) -> int:
    """How many tokens an answer may have. A program is longer than anything that is read aloud."""
    return usual * 4 if job is Job.CODE else usual


async def _after_the_notes(pieces: AsyncGenerator[str]) -> AsyncGenerator[str]:
    """Only the answer itself. While the expert notes down how it gets there, the pieces are empty."""
    notes = ""
    answers = False
    async with aclosing(pieces):
        async for piece in pieces:
            if not answers:
                notes += piece
                if end := prompts.NOTES_END.search(notes):
                    answers = True
                    piece = notes[end.end() :]
            yield piece if answers else ""
    if not answers:
        yield prompts.without_notes(notes)


async def in_time(
    pieces: AsyncGenerator[str], silence: float, start: float = math.inf
) -> AsyncGenerator[str]:
    """The same pieces, or an error when it takes too long.

    That is when nothing at all comes for the time of `silence`, or when the
    first word has not come within `start`, even if there are signs of life.
    """
    due = time.monotonic() + start
    async with aclosing(pieces):
        while True:
            limit = min(silence, max(0.0, due - time.monotonic()))
            try:
                async with asyncio.timeout(limit):
                    piece = await anext(pieces, None)
            except TimeoutError as error:
                raise ModelTooSlow(f"no answer within {min(silence, start):.0f} s") from error
            if piece is None:
                return
            if piece:
                due = math.inf
            yield piece


async def unless_it_gives_up(pieces: AsyncGenerator[str], *, web: bool, hands: bool) -> AsyncGenerator[str]:
    """Holds the first sentence back until it is clear that it is the beginning of an answer.

    `web`: it may say that somebody has to look it up; `hands`: that it takes the tools.
    """

    def judge(sentence: str) -> None:
        if hands and prompts.asks_for_hands(sentence):
            raise NeedsTheHands(sentence)
        if web and prompts.gives_up(sentence):
            raise NeedsTheWeb(sentence)

    begun = ""
    clear = False
    async with aclosing(pieces):
        async for piece in pieces:
            if clear or not piece:
                yield piece
                continue
            begun += piece
            if (end := _FIRST_SENTENCE.match(begun)) or len(begun) > _LONGEST_START:
                if end:
                    judge(end.group())
                clear = True
                yield begun
    if not clear and begun.strip():
        judge(begun)
        yield begun


# It is only read aloud as a whole anyway. 「申し訳ございません。」 alone does not yet say what is the matter.
_SORRY = (
    r"(?:申し訳(?:ございません|ありません)|すみません|恐れ入ります|お詫び(?:し|いたし|申し上げ)ます)[。！!\n]"
)
_FIRST_SENTENCE = re.compile(rf"\s*(?:{_SORRY}\s*|(?!{_SORRY}))[^。！？!?\n]+[。！？!?\n]")
_LONGEST_START = 120
