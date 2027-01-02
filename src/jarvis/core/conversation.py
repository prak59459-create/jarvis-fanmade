"""The conversation so far: the short-term memory of JARVIS."""

import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from .events import Source
from .model import Message

# A question asked longer ago than this is no longer waiting for an answer.
_STILL_WAITING = 180.0


@dataclass
class Turn:
    """One thing the user said, and the reply once there is one."""

    id: int
    user: str
    by_voice: bool = False
    heard: float = 0.0
    at: datetime = field(default_factory=datetime.now)
    reply: str = ""
    source: Source | None = None
    replied: float = 0.0
    # Seconds from the end of the utterance to the first sound of each kind of reply.
    waited: dict[str, float] = field(default_factory=dict)
    # Which AI services have seen it, and whether it was about something on the web.
    shared: set[str] = field(default_factory=set)
    looked_up: bool = False
    # It tells about the home, the computer or the plans of the user: nobody outside gets to read it.
    private: bool = False
    # It holds words that neither the user nor JARVIS has written.
    outside: bool = False
    # If it took the hands of JARVIS: the words that tell what it was about.
    by_hand: str = ""
    # It is not to be written down.
    hushed: bool = False
    # The user has said it some time ago, for now.
    late: bool = False
    on_reply: "Callable[[Turn], None]" = field(default=lambda turn: None, repr=False)

    def finish(self, reply: str, source: Source) -> None:
        self.reply, self.source, self.replied = reply, source, time.monotonic()
        self.on_reply(self)


class Conversation:
    """Remembers the last turns for the models.

    The window moves in steps, from `most` turns back to `least`: a prompt that
    begins like the one before is read from the model's cache, and one that
    drops its oldest turn every time never is.
    """

    def __init__(
        self, least: int = 6, most: int = 12, *, on_reply: Callable[[Turn], None] = lambda turn: None
    ) -> None:
        self._least, self._most = least, most
        self._on_reply = on_reply
        self._turns: list[Turn] = []
        self._count = 0

    def add(self, user: str, *, by_voice: bool = False, heard: float = 0.0) -> Turn:
        self._count += 1
        turn = Turn(self._count, user, by_voice, heard, on_reply=self._on_reply)
        if len(self._turns) >= self._most:
            self._turns = self._turns[-self._least :]
        self._turns.append(turn)
        return turn

    @property
    def latest(self) -> Turn | None:
        return self._turns[-1] if self._turns else None

    def last_reply(self) -> str:
        """The latest reply worth repeating."""
        done = [t for t in self._turns if t.reply]
        return max(done, key=lambda t: t.replied).reply if done else ""

    def answers_a_question(self, turn: Turn) -> bool:
        """Whether the expert has just asked the user something, so that this turn is the answer."""
        before = self.before(turn)
        if not before or before[-1].source is not Source.EXPERT:
            return False
        asked = before[-1].reply.rstrip().endswith(("?", "？", "か。", "か"))
        return asked and time.monotonic() - before[-1].replied < _STILL_WAITING

    def take_up(self, turns: Sequence[Turn]) -> None:
        """Goes on where the last conversation has ended."""
        for turn in turns[-self._least :]:
            self._count += 1
            turn.id = self._count
            self._turns.append(turn)

    def start_afresh(self) -> None:
        """Forgets all but what is being said just now."""
        self._turns = self._turns[-1:]

    def forget(self, turn: Turn) -> None:
        """Takes out a turn that was no part of the conversation itself, like a yes to a question of JARVIS."""
        self._turns = [t for t in self._turns if t is not turn]

    def before(self, turn: Turn) -> list[Turn]:
        """The turns before this one that have been answered."""
        return [t for t in self._turns if t.id < turn.id and t.reply]


def messages(past: Iterable[Turn], turn: Turn) -> list[Message]:
    """What was said before, then what the user said in this turn."""
    lines: list[Message] = []
    for t in past:
        lines += [{"role": "user", "content": t.user}, {"role": "assistant", "content": t.reply}]
    return [*lines, {"role": "user", "content": turn.user}]
