"""What happens inside JARVIS, told to whoever listens: the window or the terminal, and the iPad HUD later."""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

log = logging.getLogger(__name__)


class State(StrEnum):
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    SEARCHING = "SEARCHING"
    GENERATING = "GENERATING"


class Source(StrEnum):
    """Who worded a reply."""

    INSTANT = "instant"
    QUICK = "quick"
    EXPERT = "expert"
    NOTICE = "notice"


@dataclass(frozen=True)
class StateChanged:
    state: State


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
class Asking:
    """An AI service has been sent a question."""

    turn: int
    who: str
    search: bool


@dataclass(frozen=True)
class Opinion:
    """What one of several AIs answered, before the answers are put together."""

    turn: int
    who: str
    text: str


@dataclass(frozen=True)
class LookedUp:
    """The web pages an answer is based on, as title and address."""

    turn: int
    pages: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Problem:
    """Something the user should know and can do something about."""

    text: str


type Event = (
    StateChanged
    | MicrophoneTurned
    | Talking
    | Experts
    | Preferred
    | UserSaid
    | JarvisSaid
    | Asking
    | Opinion
    | LookedUp
    | Problem
)


class EventBus:
    def __init__(self) -> None:
        self._listeners: list[Callable[[Event], None]] = []

    def subscribe(self, listener: Callable[[Event], None]) -> None:
        self._listeners.append(listener)

    def publish(self, event: Event) -> None:
        for listener in self._listeners:
            try:
                listener(event)
            except Exception:
                # A broken display must not stop the conversation.
                log.exception("a listener failed on %s", event)
