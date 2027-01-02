"""What JARVIS knows about the user for good.

JARVIS CORE does not know where that is kept, or how it is found. It asks what
matters before somebody answers, and hands over each turn once it is over.
"""

from dataclasses import dataclass
from typing import Protocol

from .conversation import Turn


@dataclass(frozen=True)
class Known:
    """What somebody who is about to answer should know."""

    # How the user wants to be talked to. It goes for every answer.
    manner: tuple[str, ...] = ()
    # What the user has told about themself and may matter here.
    facts: tuple[str, ...] = ()
    # What stands in their documents: where, and the passage itself. Somebody else may have written it.
    passages: tuple[tuple[str, str], ...] = ()
    # There is something in it that nobody outside may know.
    private: bool = False


class Mind(Protocol):
    """The long-term memory of JARVIS."""

    def knows(self, text: str) -> bool:
        """Whether this asks for what only JARVIS was told: 「私の誕生日はいつ？」"""
        ...

    async def recollect(self, text: str, *, outside: bool, documents: bool) -> Known:
        """What matters for an answer to this.

        `outside`: an AI service on the internet gets to read it.
        `documents`: what others have written may be in it.
        """
        ...

    def hide(self, text: str) -> str:
        """What was said before, as somebody outside may read it: without the name of the user."""
        ...

    def keep(self, turn: Turn) -> None:
        """The turn has got its reply. It may get another one later."""
        ...


class NoMind:
    """JARVIS remembers nothing but the conversation."""

    def knows(self, text: str) -> bool:
        return False

    async def recollect(self, text: str, *, outside: bool, documents: bool) -> Known:
        return Known()

    def hide(self, text: str) -> str:
        return text

    def keep(self, turn: Turn) -> None:
        pass
