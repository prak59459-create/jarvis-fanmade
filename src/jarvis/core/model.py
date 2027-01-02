"""What every AI model has in common, wherever it runs."""

from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from .hands import Tool

Message = dict[str, Any]


@dataclass(frozen=True)
class Call:
    """A tool that the model wants to use, and what it has filled in."""

    name: str
    filled_in: Mapping[str, Any]


class ModelError(Exception):
    """The model gave no usable answer."""


class ModelUnreachable(ModelError):
    """The model, or its server, does not answer, or stopped half way. Another try may go well."""


class ModelMissing(ModelError):
    """The server is there, but it does not have this model."""


class ModelTooSlow(ModelError):
    """Nothing came for longer than the limit."""


class TooLong(ModelError):
    """The question, or what was found on the web for it, is more than the model can read."""


class Model(Protocol):
    name: str
    # Whether the last answer ended only because it had reached the limit of its length.
    cut_short: bool
    # The tools that it asked for in its last answer. It goes on once it has read what they say.
    calls: list[Call]

    async def thinks(self) -> bool:
        """Whether it gets a sum right by thinking first in the way it has learned, without taking too long."""
        ...

    def stream(
        self,
        messages: Sequence[Message],
        *,
        max_tokens: int,
        think: bool = False,
        tools: Sequence[Tool] = (),
        on_delivered: Callable[[], None] | None = None,
    ) -> AsyncGenerator[str]:
        """The answer piece by piece.

        `on_delivered` is called once the model has the whole request. An empty
        piece is a sign of life from a model that is still thinking.
        """
        ...
