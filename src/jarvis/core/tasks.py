"""Work that goes on while the conversation continues."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from enum import StrEnum

log = logging.getLogger(__name__)


class TaskStatus(StrEnum):
    QUEUED = "queued"
    STARTING = "starting"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


_OVER = (TaskStatus.DONE, TaskStatus.FAILED, TaskStatus.CANCELLED)


class Task:
    """One piece of work. It is RUNNING only once the work itself has said that it began."""

    def __init__(self, id: int, title: str, on_change: Callable[[], None]) -> None:
        self.id = id
        self.title = title
        self.status = TaskStatus.STARTING
        self.searching = False
        self.acting = False
        self.producing = False
        # Who works on it, once that is known.
        self.who = ""
        self.created = time.perf_counter()
        # What several do for it side by side
        self.parts: list[Task] = []
        self._on_change = on_change
        self._settled = asyncio.Event()

    @property
    def over(self) -> bool:
        return self.status in _OVER

    @property
    def began_already(self) -> bool:
        return self.status is TaskStatus.RUNNING

    def began(self) -> None:
        """Called by the work when it has really started."""
        if self.status is TaskStatus.STARTING:
            self._become(TaskStatus.RUNNING)

    def waits(self) -> None:
        """Called by the work when it can't start yet."""
        if self.status is TaskStatus.STARTING:
            self._become(TaskStatus.QUEUED)

    def goes_on(self) -> None:
        """Called by the work when it can start now."""
        if self.status is TaskStatus.QUEUED:
            self._become(TaskStatus.STARTING)

    def goes_to(self, who: str) -> None:
        """Called by the work when somebody else takes it on."""
        if self.who != who:
            self.who = who
            self._on_change()

    def searches(self, now: bool) -> None:
        """Called by the work when it begins or stops to look something up."""
        if self.searching is not now:
            self.searching = now
            self._on_change()

    def acts(self, now: bool) -> None:
        """Called by the work when it begins or stops to switch, move or start something."""
        if self.acting is not now:
            self.acting = now
            self._on_change()

    def produces(self) -> None:
        """Called by the work when the first part of the result is there."""
        if not self.producing and not self.over:
            self.producing = True
            self._on_change()

    def stands_still(self) -> None:
        """Called by the work when the result has broken off and has to come anew."""
        if self.producing:
            self.producing = False
            self._on_change()

    async def outcome_of_start(self, limit: float) -> TaskStatus:
        """Waits until it is known whether the work began, but no longer than the limit."""
        try:
            async with asyncio.timeout(limit):
                await self._settled.wait()
        except TimeoutError:
            log.warning("task %d did not confirm that it began", self.id)
        return self.status

    def _become(self, status: TaskStatus) -> None:
        self.status = status
        if status is not TaskStatus.STARTING:
            self._settled.set()
        self._on_change()


class WorkFailed(Exception):
    """The work ended without a result, and the user has been told."""


class Slots:
    """Something that only so many tasks can use at the same time, like the GPU. The rest wait their turn."""

    def __init__(self, count: int) -> None:
        self._free = asyncio.Semaphore(count)

    @property
    def taken(self) -> bool:
        return self._free.locked()

    @asynccontextmanager
    async def used_by(self, task: Task) -> AsyncIterator[None]:
        if self._free.locked():
            task.waits()
        async with self._free:
            task.goes_on()
            yield


class TaskManager:
    """Runs work in the background."""

    def __init__(self, on_change: Callable[[], None] = lambda: None) -> None:
        self._running: dict[Task, asyncio.Task[TaskStatus]] = {}
        self._on_change = on_change
        self._count = 0

    @property
    def active(self) -> list[Task]:
        return list(self._running)

    def submit(self, title: str, work: Callable[[Task], Awaitable[None]]) -> Task:
        self._count += 1
        task = Task(self._count, title, self._on_change)
        job = asyncio.create_task(_run(task, work), name=f"task-{task.id}")
        self._running[task] = job
        # Not at the end of the work itself: what is cancelled before its first step has no end.
        job.add_done_callback(lambda job: self._over(task, job))
        self._on_change()
        return task

    @contextmanager
    def part(self, whole: Task, title: str) -> Iterator[Task]:
        """A piece of some work, to be shown by itself as long as this lasts."""
        self._count += 1
        part = Task(self._count, title, self._on_change)
        whole.parts.append(part)
        self._on_change()
        try:
            yield part
        finally:
            whole.parts.remove(part)
            self._on_change()

    async def cancel_all(self) -> int:
        """Ends everything, waiting or running; returns how many there were."""
        running = list(self._running.values())
        for job in running:
            job.cancel()
        await asyncio.gather(*running, return_exceptions=True)
        return len(running)

    def _over(self, task: Task, job: asyncio.Task[TaskStatus]) -> None:
        self._running.pop(task, None)
        end = TaskStatus.CANCELLED if job.cancelled() else job.result()
        task._become(end)
        log.info("task %d %s after %.1f s", task.id, end, time.perf_counter() - task.created)


async def _run(task: Task, work: Callable[[Task], Awaitable[None]]) -> TaskStatus:
    try:
        await work(task)
    except WorkFailed:
        return TaskStatus.FAILED
    except Exception:
        log.exception("task %d failed: %s", task.id, task.title)
        return TaskStatus.FAILED
    return TaskStatus.DONE
