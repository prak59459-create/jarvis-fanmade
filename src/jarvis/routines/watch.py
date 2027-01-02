"""Notices when something comes true that a rule waits for."""

from datetime import datetime

from .conditions import Becomes, Condition, Crosses, Those, World, all_of


class Watch:
    """Keeps an eye on one condition. What was so before JARVIS first looked is mostly nothing new."""

    def __init__(self, condition: Condition, told: Those = frozenset()) -> None:
        """`told`: for which of the things it was so, and had been told, when JARVIS looked last."""
        self.condition = condition
        # For which it was told. It counts again only after it was not so in between.
        self.told = told
        self._so = told
        self._since: dict[str, datetime] = {}
        # What has been seen at all
        self._known = told

    @property
    def _counts_already(self) -> bool:
        """「28度を超えたら」 is meant for now if it is 30 already, and a window that stands open for ten minutes
        may have been opened before that was said. But a door is not opened by being open."""
        lasts = isinstance(self.condition, Becomes) and self.condition.lasting > 0
        return lasts or isinstance(self.condition, Crosses)

    def look(self, world: World, now: datetime, *, matters: bool = True) -> Those:
        """For which of the things it has come true, each once.

        `matters`: whether this is one of the hours at which it is to be told.
        """
        everything = all_of(self.condition)
        surely = self.condition.those(world, frozenset())
        # What can't be seen just now, or is too close to the line to tell, is as it was.
        unclear = self.condition.those(world, everything) - surely
        so = surely | (unclear & self._so)
        told = self.told & so
        for thing in so - self._so:
            self._since[thing] = now
            if thing not in self._known and not self._counts_already:
                told |= {thing}
        self._known |= everything - unclear
        self._so = so
        ready = frozenset(thing for thing in so - told if self._lasts(thing, now) >= self.condition.lasting)
        # What has happened at another hour is over; but what is still so when the hour comes counts then.
        self.told = told | ready if matters or not self._counts_already else told
        return ready if matters else frozenset()

    def _lasts(self, thing: str, now: datetime) -> float:
        return (now - self._since.setdefault(thing, now)).total_seconds()

    def soon(self, now: datetime) -> float | None:
        """In how many seconds something will have been so for long enough, if it stays like that."""
        left = [self.condition.lasting - self._lasts(thing, now) for thing in self._so - self.told]
        return min((seconds for seconds in left if seconds > 0), default=None)
