"""Feels whether JARVIS is alive: the thread of the window, and the one in which everything else happens."""

import faulthandler
from collections.abc import Callable
from typing import IO

from PySide6.QtCore import QObject, QTimer

from ..guard import BEAT, Guard
from .worker import Worker

# If one of them does not go on for so long, it is written down where. A little later the guard loses its patience.
_SHOWS_WHERE = 45.0
# So long the end may take. After that everything is dropped where it stands.
_LONGEST_END = 60.0


class Pulse(QObject):
    """Every few seconds it lets the guard know that both are alive.

    `crashes` is where it shows what one of them was doing that was not. `guarded` tells whether JARVIS is to be
    brought back then, and `seen` whether its window can be seen.
    """

    def __init__(
        self,
        worker: Worker,
        guard: Guard,
        crashes: IO[str],
        *,
        guarded: Callable[[], bool],
        seen: Callable[[], bool],
        beat: float = BEAT,
    ) -> None:
        super().__init__()
        self._worker, self._guard, self._crashes = worker, guard, crashes
        self._guarded, self._seen = guarded, seen
        self._answered = True
        self._timer = QTimer(self, interval=int(beat * 1000))
        self._timer.timeout.connect(self._beat)

    def begin(self) -> None:
        self._timer.start()
        self._beat()

    def end(self) -> None:
        """JARVIS is about to end."""
        if self._timer.isActive():
            self._timer.stop()
            self._guard.goodbye()
            faulthandler.dump_traceback_later(_LONGEST_END, exit=True, file=self._crashes)

    def over(self) -> None:
        """It has ended."""
        self.end()
        faulthandler.cancel_dump_traceback_later()

    def _beat(self) -> None:
        if not self._answered:
            # Over there nothing goes on. The guard hears nothing either, until it has had enough.
            return
        self._answered = False
        self._worker.do(self._hear)
        faulthandler.dump_traceback_later(_SHOWS_WHERE, file=self._crashes)
        self._guard.beat(seen=self._seen(), wanted=self._guarded())

    def _hear(self) -> None:
        self._answered = True
