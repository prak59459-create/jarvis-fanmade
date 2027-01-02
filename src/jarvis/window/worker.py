"""The thread in which JARVIS lives. The window has its own, so that neither has to wait for the other."""

import asyncio
import logging
import threading
from collections.abc import Callable, Coroutine
from contextlib import suppress
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal, Slot

log = logging.getLogger(__name__)


class Worker(QObject):
    """An event loop in another thread, and the way there and back."""

    _news = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._news.connect(self._hear, Qt.ConnectionType.QueuedConnection)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="JARVIS", daemon=True)
        self._thread.start()

    def do(self, call: Callable[..., object], *arguments: Any) -> None:
        """From the window: has something done over there."""
        self._loop.call_soon_threadsafe(call, *arguments)

    def tell(self, call: Callable[[], object]) -> None:
        """From over there: has something done in the thread of the window."""
        with suppress(RuntimeError):  # The window is gone.
            self._news.emit(call)

    def close(self) -> None:
        """Ends the thread, and whatever is still going on there."""

        async def wind_up() -> None:
            left = asyncio.all_tasks() - {asyncio.current_task()}
            for task in left:
                task.cancel()
            await asyncio.gather(*left, return_exceptions=True)
            self._loop.stop()

        asyncio.run_coroutine_threadsafe(wind_up(), self._loop)
        self._thread.join(5)

    @Slot(object)
    def _hear(self, call: Callable[[], object]) -> None:
        call()


class Job:
    """Something that is being done over there. When it is over, `then` is called in the window."""

    def __init__(self, worker: Worker, work: Coroutine[Any, Any, Any], then: Callable[["Job"], None]) -> None:
        self.result: Any = None
        self.error: Exception | None = None
        self.running = True
        self._worker, self._then = worker, then
        self._task: asyncio.Task[Any] | None = None
        worker.do(self._begin, work)

    def stop(self) -> None:
        """Ends it before its time. It can still clean up, so it takes a moment."""
        self._worker.do(self._cancel)

    def _cancel(self) -> None:
        # Not a second time: that would break off the cleaning up.
        if self._task and not self._task.cancelling():
            self._task.cancel()

    def _begin(self, work: Coroutine[Any, Any, Any]) -> None:
        self._task = asyncio.get_running_loop().create_task(work)
        self._task.add_done_callback(self._over)

    def _over(self, task: asyncio.Task[Any]) -> None:
        if not task.cancelled():
            if isinstance(error := task.exception(), Exception):
                log.error("a job failed", exc_info=error)
                self.error = error
            else:
                self.result = task.result()
        self._worker.tell(self._end)

    def _end(self) -> None:
        self.running = False
        self._then(self)
