"""Finds what means the same in other words: 「何が食べられないんだっけ」 and 「卵アレルギー」.

A small model turns a text into a row of numbers. Texts about the same thing get
rows that point the same way. It works on the CPU, so the GPU stays free.
"""

import asyncio
import logging
import time
from collections.abc import Sequence

import numpy as np
import numpy.typing as npt

from ..core.model import ModelError
from ..core.ollama import OllamaModel

log = logging.getLogger(__name__)

Vector = npt.NDArray[np.float32]

# The model makes 768 numbers, the first of which say the most. With 512 of them it is as good (docs/phase7.md).
SIZE = 512
# The user waits for the answer, and it can do without this.
_PATIENCE = 1.5
_LONG = 120.0
# If the model is not there, it is not asked again for a while.
_PAUSE = 60.0


class Meaning:
    def __init__(self, model: OllamaModel) -> None:
        self._model = model
        self._silent_until = 0.0
        # A question that has taken too long. The next one doesn't wait for its turn behind it.
        self._late: asyncio.Task[Vector | None] | None = None

    @property
    def name(self) -> str:
        return self._model.name

    async def of_question(self, text: str) -> Vector | None:
        """What a question means. None if the model is not there, or takes too long."""
        if self._late and not self._late.done():
            return None
        # If it is late because the model is being loaded, that is to go on.
        self._late = asyncio.create_task(self._ask([f"task: search result | query: {text}"]))
        try:
            found = await asyncio.wait_for(asyncio.shield(self._late), _PATIENCE)
        except TimeoutError:
            log.info("%s takes too long for a question", self.name)
            return None
        return None if found is None else found[0]

    async def of_texts(self, texts: Sequence[tuple[str, str]]) -> Vector | None:
        """What some texts mean, one row for each; every text with its title, if it has one."""
        return await self._ask([f"title: {title or 'none'} | text: {text}" for title, text in texts])

    async def close(self) -> None:
        if self._late:
            self._late.cancel()
            await asyncio.gather(self._late, return_exceptions=True)

    async def _ask(self, texts: list[str]) -> Vector | None:
        if time.monotonic() < self._silent_until:
            return None
        try:
            rows = np.array(await self._model.embed(texts, limit=_LONG), np.float32)[:, :SIZE]
        except (ModelError, ValueError, IndexError) as error:
            self._silent_until = time.monotonic() + _PAUSE
            log.warning("%s says nothing: %s: %s", self.name, type(error).__name__, error)
            return None
        length = np.maximum(np.linalg.norm(rows, axis=1, keepdims=True), 1e-9)
        return np.asarray(rows / length, np.float32)


def packed(vector: Vector) -> bytes:
    """For the database, in half the space."""
    return vector.astype(np.float16).tobytes()


def unpacked(rows: Sequence[bytes]) -> Vector:
    return np.frombuffer(b"".join(rows), np.float16).reshape(len(rows), -1).astype(np.float32)
