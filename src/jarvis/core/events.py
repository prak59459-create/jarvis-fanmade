"""What happens inside JARVIS, told to whoever listens: the window or the terminal, and the iPad."""

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

log = logging.getLogger(__name__)


class State(StrEnum):
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    SEARCHING = "SEARCHING"
    # Something is being switched, moved, started …
    EXECUTING = "EXECUTING"
    GENERATING = "GENERATING"


class Source(StrEnum):
    """Who worded a reply."""

    INSTANT = "instant"
    QUICK = "quick"
    EXPERT = "expert"
    # What came of a deed, or what a look at something has shown
    HANDS = "hands"
    NOTICE = "notice"


@dataclass(frozen=True)
class StateChanged:
    state: State


@dataclass(frozen=True)
class Errand:
    """Something that goes on in the background. `doing` is IDLE while it waits for its turn."""

    id: int
    title: str
    doing: State
    # Who works on it, once that is known.
    who: str
    # On the clock that `time.perf_counter` reads.
    since: float
    # Whether it is only a part of another one
    part: bool = False


@dataclass(frozen=True)
class Errands:
    """All that goes on in the background from now on."""

    now: tuple[Errand, ...]


@dataclass(frozen=True)
class MicrophoneTurned:
    """When JARVIS listens from now on: "off", "standby" or "open"; None if there is no microphone."""

    mode: str | None


@dataclass(frozen=True)
class Talking:
    """JARVIS has begun to read a reply aloud, or has come to its end."""

    now: bool


@dataclass(frozen=True)
class Experts:
    """Who can answer: the model on this computer, and the AI services by id and name."""

    here: str
    services: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Preferred:
    """Who answers first from now on: "local", "cloud" or the id of a service."""

    who: str


@dataclass(frozen=True)
class UserSaid:
    turn: int
    text: str
    by_voice: bool


@dataclass(frozen=True)
class JarvisSaid:
    """One sentence, or one line of code.

    `first` starts a new reply, `new_line` a new line in it; `by` is the AI service that worded it.
    """

    turn: int
    text: str
    source: Source
    first: bool = True
    by: str = ""
    code: bool = field(default=False, compare=False)
    new_line: bool = field(default=True, compare=False)


@dataclass(frozen=True)
class Waited:
    """The user has had to wait for so many seconds until they heard something of JARVIS."""

    # "start", "claps", "first reply" or "answer"
    what: str
    # Who has worded it: a source, or the name of an AI service
    who: str
    by_voice: bool
    seconds: float


@dataclass(frozen=True)
class WaitsForYes:
    """JARVIS has asked something that takes a yes or a no, or that is settled."""

    now: bool


@dataclass(frozen=True)
class Rings:
    """JARVIS calls the user: for a "timer", an "alarm" or a "note". Without any of these it has stopped."""

    tone: str = ""
    text: str = ""
    # Who wants to hear of it again later usually wants that after so many seconds.
    later: float = 0.0


@dataclass(frozen=True)
class IpadsConnected:
    """How many iPads show all this from now on."""

    count: int


@dataclass(frozen=True)
class Panel:
    """What is to be shown beside the conversation, such as "weather" or "home"."""

    name: str
    content: Mapping[str, Any]


@dataclass(frozen=True)
class Recorded:
    """JARVIS has done something, or tried to. The record tells what."""


@dataclass(frozen=True)
class Remembered:
    """What JARVIS keeps in mind has changed."""


@dataclass(frozen=True)
class Asking:
    """An AI service has been sent a question."""

    turn: int
    who: str
    search: bool
    # The question itself, if it is only a part of what the user has asked
    what: str = ""

    @property
    def shown(self) -> str:
        """For the screens: it is a sign that something has left the computer."""
        about = f"「{self.what}」を " if self.what else ""
        return f"{about}{self.who} {'で調べています…' if self.search else 'に質問を送りました'}"


@dataclass(frozen=True)
class Opinion:
    """What one of several AIs answered, before the answers are put together."""

    turn: int
    who: str
    text: str
    # It has read what the others have answered.
    reconsidered: bool = False

    @property
    def title(self) -> str:
        return f"{self.who} の{'見直した' if self.reconsidered else ''}答え"


@dataclass(frozen=True)
class PartLookedUp:
    """What was found about one part of a question that is looked up from several sides."""

    turn: int
    question: str
    who: str = ""
    # Empty if nobody has found anything
    text: str = ""
    pages: tuple[tuple[str, str], ...] = ()

    @property
    def shown(self) -> str:
        return self.text or "（調べられませんでした）"


@dataclass(frozen=True)
class LookedUp:
    """The web pages an answer is based on, as title and address."""

    turn: int
    pages: tuple[tuple[str, str], ...]


class Outcome(StrEnum):
    """What has become of something that was to be done."""

    DONE = "done"
    FAILED = "failed"
    STOPPED = "stopped"


@dataclass(frozen=True)
class ErrandOver:
    """An expert is through with a request, or has given up."""

    asked: str
    # What sort of request it was, as the router calls them
    job: str
    # Who has worked on it
    who: str
    seconds: float
    outcome: Outcome
    answer: str
    pages: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Problem:
    """Something the user should know and can do something about."""

    text: str


@dataclass(frozen=True)
class Aside:
    """Something the user may want to know. It is only shown."""

    text: str


type Event = (
    StateChanged
    | Errands
    | MicrophoneTurned
    | Talking
    | Experts
    | Preferred
    | UserSaid
    | JarvisSaid
    | Waited
    | WaitsForYes
    | Rings
    | IpadsConnected
    | Panel
    | Recorded
    | Remembered
    | Asking
    | Opinion
    | PartLookedUp
    | LookedUp
    | ErrandOver
    | Problem
    | Aside
)


class EventBus:
    def __init__(self) -> None:
        self._listeners: list[Callable[[Event], None]] = []

    def subscribe(self, listener: Callable[[Event], None]) -> Callable[[], None]:
        """From now on the listener is told everything, until what this returns is called."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def publish(self, event: Event) -> None:
        for listener in tuple(self._listeners):
            try:
                listener(event)
            except Exception:
                # A broken display must not stop the conversation.
                log.exception("a listener failed on %s", event)
