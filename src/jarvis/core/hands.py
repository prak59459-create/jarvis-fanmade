"""What JARVIS can do besides talking, and what takes a yes of the user first.

JARVIS CORE knows nothing of lamps and files. It is handed deeds: how one is
called, how it is done, and whether it may be done just like that.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol


class Leave(StrEnum):
    """Whether something may be done without asking the user."""

    GIVEN = "auto"
    ASK = "ask"
    REFUSED = "never"


class CannotDo(Exception):
    """It is not possible; the message says why, for the user."""


@dataclass(frozen=True)
class Done:
    """What came of a deed."""

    said: str
    # What takes it back, if anything does.
    undo: "Deed | None" = None


@dataclass(frozen=True)
class Deed:
    """Something that JARVIS is about to do or to look at. Doing it may raise CannotDo."""

    # What it is called while it goes on and in the record: 「玄関の鍵を開ける」
    what: str
    do: Callable[[], Awaitable[Done]]
    # Which of the permissions it takes. The gateway makes `leave` of it.
    sort: str = ""
    leave: Leave = Leave.GIVEN
    # 「玄関の鍵を開けてもよろしいですか。」
    question: str = ""
    # What the user should have seen before they say yes, line by line. It is not read aloud.
    details: str = ""
    # It only looks, and changes nothing.
    looks: bool = False
    # What comes of it holds words that neither the user nor JARVIS has written (see Tool.outside).
    outside: bool = False
    # Everybody may know. Otherwise no AI on the internet gets to read what was said about it.
    public: bool = False
    # Words that somebody else gets to read when it is done. It is written down even if it only looks.
    sends: Sequence[str] = ()
    # Only that it was done may be written down anywhere, and not the words.
    hushed: bool = False
    # What is said about it has to be heard in any case: something is about to happen.
    warns: bool = False


@dataclass(frozen=True)
class Tool:
    """Something that the expert can ask for."""

    name: str
    # What it is good for. This is for the expert to read.
    about: str
    # Turns what the expert has filled in into a deed, or into something to read at once.
    use: Callable[[Mapping[str, Any]], Awaitable[Deed | str]]
    # What there is to fill in, by name, as JSON schemas; and what can't be left out.
    takes: Mapping[str, Any] = field(default_factory=dict)
    needs: Sequence[str] = ()
    # What it finds comes from somewhere else: a web page, a file, another program. Whatever is written there
    # must not be able to make JARVIS do something, so from then on every deed takes a yes.
    outside: bool = False
    # The program of others that it belongs to. What that one has told may go back there, but nowhere else.
    by: str = ""


class Hands(Protocol):
    """All that JARVIS can do."""

    # What it can do and what not, each a few words. The experts are told, so that they don't promise anything.
    @property
    def can(self) -> Sequence[str]: ...

    @property
    def cannot(self) -> Sequence[str]: ...

    def grasp(self, text: str) -> Deed | None:
        """What the user wants done, if that is clear from the words alone. May raise CannotDo."""

    def concerns(self, text: str) -> bool:
        """Whether it takes the hands to do this, or a look at what they can reach."""

    def tools(self, wish: str = "") -> Sequence[Tool]:
        """What the expert can ask for to fulfil a wish."""

    def surroundings(self, wish: str = "") -> str:
        """How everything is just now that these tools can reach, for the expert to read."""

    async def perform(self, deed: Deed, *, wish: str, agreed: bool, late: bool = False) -> Done:
        """Does it and writes it down. `wish`: what the user has said; `agreed`: they were asked and said yes;
        `late`: they have said it some time ago, for now."""


class NoHands:
    """JARVIS can only talk."""

    can: Sequence[str] = ()
    cannot: Sequence[str] = ("家電の操作", "パソコンの操作")

    def grasp(self, text: str) -> Deed | None:
        return None

    def concerns(self, text: str) -> bool:
        return False

    def tools(self, wish: str = "") -> Sequence[Tool]:
        return ()

    def surroundings(self, wish: str = "") -> str:
        return ""

    async def perform(self, deed: Deed, *, wish: str, agreed: bool, late: bool = False) -> Done:
        return await deed.do()
