"""A reply on its way to the user: shown sentence by sentence, and read aloud."""

import logging
import time
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from typing import Protocol

from . import instant
from .calls import Bell, Tone
from .conversation import Conversation, Turn
from .events import EventBus, JarvisSaid, LookedUp, Source, Waited
from .expert import HERE, Expert
from .text import Segment, SentenceSplitter, cut, speakable, without_label

log = logging.getLogger(__name__)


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


class Answer:
    """An answer on its way to the user, sentence by sentence."""

    def __init__(
        self,
        mouth: Mouth,
        bus: EventBus,
        conversation: Conversation,
        turn: Turn,
        *,
        one_of_many: bool,
        tone: Tone | None = None,
    ) -> None:
        self.told = False
        self.pages: tuple[tuple[str, str], ...] = ()
        self._mouth = mouth
        self._bus = bus
        self._conversation = conversation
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
            self.rests_on((page.title, page.url) for page in expert.pages)
        if self.pages:
            self._bus.publish(LookedUp(self._turn.id, self.pages))

    def rests_on(self, pages: Iterable[tuple[str, str]]) -> None:
        """It was looked up, on these pages, as far as they are known."""
        self._turn.looked_up = True
        self.pages = tuple(pages)

    def pause(self) -> None:
        """Nothing more comes for now, so something else can be said."""
        if self._speech:
            self._speech.close()
            self._speech = None

    def begin_anew(self) -> None:
        """What was said so far has broken off. The answer comes once more, from its beginning."""
        self.pause()
        self._splitter = SentenceSplitter()
        self._whole = ""
        self.told = self._code_mentioned = False

    def close(self) -> None:
        """Ends the reply, finished or not. What was said stays in the conversation."""
        self.pause()
        if self.told:
            self._turn.finish(self.whole, Source.EXPERT)

    @property
    def whole(self) -> str:
        """All of it so far, as it is written."""
        return without_label(self._whole).strip()

    def _tell(self, segment: Segment) -> None:
        turn = self._turn
        if self._speech is None:
            self._speech = self._mouth.open(
                urgent=False,
                on_start=lambda: note(self._bus, turn, "answer", self._by or Source.EXPERT),
                tone=self._tone,
            )
            if self._one_of_many or self._conversation.latest is not turn:
                self._tell_which()
        self._bus.publish(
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
        which = about(self._turn)
        self._bus.publish(JarvisSaid(self._turn.id, which, Source.EXPERT, by=self._by))
        self.told = True
        assert self._speech
        self._speech.feed(which)


def about(turn: Turn) -> str:
    """What something is about that comes when the user is thinking of something else."""
    asked = instant.tidy(turn.user).rstrip("。、.,?？!！")
    return f"「{asked}」の件です。" if len(asked) <= 20 else "先ほどのご質問の件です。"


def read(speech: Speech, text: str) -> None:
    """Reads a whole reply aloud, one sentence at a time: the first is made sooner than all of it."""
    code_mentioned = False
    for segment in cut(text):
        if not segment.code:
            speech.feed(speakable(segment.text))
        elif not code_mentioned:
            code_mentioned = True
            speech.feed(instant.CODE_ON_SCREEN)
    speech.close()


def note(bus: EventBus, turn: Turn, what: str, who: str) -> None:
    """Tells how long the user has waited for the first sound of a reply."""
    if what in turn.waited or turn.late:
        return
    seconds = turn.waited[what] = time.perf_counter() - turn.heard
    log.info("turn %d: %s after %.0f ms", turn.id, what, seconds * 1000)
    bus.publish(Waited(what, who, turn.by_voice, seconds))
