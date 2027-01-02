"""What the iPad shows, as plain data: the same as the window, put together from the same events."""

import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from ..core.events import (
    Aside,
    Asking,
    Errand,
    Errands,
    Event,
    Experts,
    JarvisSaid,
    LookedUp,
    MicrophoneTurned,
    Opinion,
    Panel,
    PartLookedUp,
    Preferred,
    Problem,
    Rings,
    Source,
    State,
    StateChanged,
    Talking,
    UserSaid,
    WaitsForYes,
)
from ..core.expert import HERE
from ..core.text import gap

type News = dict[str, Any]

# Older ones make room, so that JARVIS can run for weeks.
_MOST = 100
_MOST_PAGES = 3


@dataclass
class Part:
    text: str
    code: bool = False


@dataclass
class Entry:
    """One thing that was said. It can grow while JARVIS is still at it."""

    id: int
    # "user", "jarvis", "opinion", "aside" or "problem"
    kind: str
    name: str = ""
    parts: list[Part] = field(default_factory=list)
    # The web pages it is based on, as title and address.
    pages: list[tuple[str, str]] = field(default_factory=list)
    # Seconds since 1970
    at: float = field(default_factory=lambda: round(time.time(), 1))


def _named(pages: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    return [(title or url, url) for title, url in pages[:_MOST_PAGES]]


class Board:
    """Keeps all that is to be seen.

    Whatever changes is told as a piece of news, which is a part of the whole:
    who has seen everything once and every piece of news since then knows it all.
    """

    def __init__(self, clock: Callable[[], float] = time.perf_counter) -> None:
        self._clock = clock
        self._state: dict[str, Any] = {
            "doing": State.IDLE,
            "talking": False,
            "microphone": None,
            "asks": False,
        }
        self._experts: dict[str, Any] = {"here": "", "services": [], "first": HERE}
        self._errands: tuple[Errand, ...] = ()
        self._rings: dict[str, Any] = asdict(Rings())
        self._entries: deque[Entry] = deque(maxlen=_MOST)
        self._count = 0
        # The replies that may still go on, and the last thing that was said to each turn.
        self._replies: dict[tuple[int, Source, str], Entry] = {}
        self._answers: dict[int, Entry] = {}
        # What there is besides the conversation, such as the weather.
        self._panels: News = {}

    @property
    def lively(self) -> bool:
        """Whether there are voices to be seen just now."""
        return bool(self._state["talking"]) or self._state["microphone"] == "open"

    def everything(self) -> News:
        return {
            "state": self._state,
            "experts": self._experts,
            "tasks": self._tasks(),
            "rings": self._rings,
            "entries": [asdict(entry) for entry in self._entries],
            **self._panels,
        }

    def take(self, event: Event) -> News:
        """Writes down what has happened. What this returns has to be told; it may be nothing."""
        match event:
            case StateChanged(state=state):
                return self._is_now(doing=state)
            case Talking(now=now):
                return self._is_now(talking=now)
            case MicrophoneTurned(mode=mode):
                return self._is_now(microphone=mode)
            case WaitsForYes(now=now):
                return self._is_now(asks=now)
            case Experts(here=here, services=services):
                self._experts |= {"here": here, "services": [list(service) for service in services]}
                return {"experts": self._experts}
            case Preferred(who=who):
                self._experts["first"] = who
                return {"experts": self._experts}
            case Panel(name=name, content=content):
                self._panels[name] = content
                return {name: content}
            case Errands(now=errands):
                self._errands = errands
                return {"tasks": self._tasks()}
            case Rings():
                self._rings = asdict(event)
                return {"rings": self._rings}
            case UserSaid(text=text):
                return self._add("user", text)
            case JarvisSaid():
                return self._say(event)
            case Asking():
                return self._add("aside", event.shown)
            case Opinion(text=text):
                return self._add("opinion", text, name=event.title)
            case PartLookedUp(question=question, pages=pages):
                return self._add("opinion", event.shown, name=question, pages=pages)
            case LookedUp(turn=turn, pages=pages):
                entry = self._answers.get(turn) or self._new("aside")
                entry.pages = _named(pages)
                return {"entry": asdict(entry)}
            case Aside(text=text):
                return self._add("aside", text)
            case Problem(text=text):
                return self._add("problem", text)
            case _:
                return {}

    def _is_now(self, **how: object) -> News:
        self._state |= how
        return {"state": self._state}

    def _tasks(self) -> list[dict[str, Any]]:
        # The clock of the iPad may be wrong, so it is told for how long they have been going on.
        now = self._clock()
        return [
            {
                "id": errand.id,
                "title": errand.title,
                "doing": errand.doing,
                "who": errand.who,
                "seconds": round(now - errand.since, 1),
            }
            for errand in self._errands
        ]

    def _say(self, event: JarvisSaid) -> News:
        key = (event.turn, event.source, event.by)
        entry = None if event.first else self._replies.get(key)
        if entry is None:
            entry = self._new("jarvis", name=f"JARVIS（{event.by}）" if event.by else "JARVIS")
            self._replies[key] = self._answers[event.turn] = entry
            entry.parts.append(Part(event.text, event.code))
            return {"entry": asdict(entry)}
        last = entry.parts[-1]
        if last.code is not event.code:
            entry.parts.append(Part(event.text, event.code))
            return {"more": {"id": entry.id, "text": event.text, "code": event.code}}
        more = gap(last.text, event.text, new_line=event.new_line or event.code) + event.text
        last.text += more
        return {"more": {"id": entry.id, "text": more, "code": event.code}}

    def _add(self, kind: str, text: str, *, name: str = "", pages: Sequence[tuple[str, str]] = ()) -> News:
        entry = self._new(kind, name=name)
        entry.parts.append(Part(text))
        entry.pages = _named(pages)
        return {"entry": asdict(entry)}

    def _new(self, kind: str, *, name: str = "") -> Entry:
        self._count += 1
        if len(self._entries) == _MOST:
            self._forget(self._entries[0])
        entry = Entry(self._count, kind, name)
        self._entries.append(entry)
        return entry

    def _forget(self, entry: Entry) -> None:
        for known in (self._replies, self._answers):
            for key in [key for key, value in known.items() if value is entry]:
                del known[key]  # type: ignore[arg-type]
