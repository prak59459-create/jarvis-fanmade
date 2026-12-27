"""What every AI model has in common, wherever it runs."""

from collections.abc import AsyncGenerator, Callable, Sequence
from typing import Protocol

Message = dict[str, str]


class ModelError(Exception):
    """The model gave no usable answer."""


class ModelUnreachable(ModelError):
    """The server of the model does not answer, or stopped half way."""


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

    async def thinks(self) -> bool:
        """Whether it gets a sum right by thinking first in the way it has learned, without taking too long."""
        ...

    def stream(
        self,
        messages: Sequence[Message],
        *,
        max_tokens: int,
        think: bool = False,
        on_delivered: Callable[[], None] | None = None,
    ) -> AsyncGenerator[str]:
        """The answer piece by piece.

        `on_delivered` is called once the model has the whole request. An empty
        piece is a sign of life from a model that is still thinking.
        """
        ...
