"""Joins all that JARVIS has its hands on, and lets nothing through that the user has not allowed.

Whatever is done passes `perform`: from the words of the user, from the expert's
tools, or from a tap on a screen. There it is checked, written down, and kept in
mind for as long as it can be taken back.
"""

import asyncio
import json
import logging
import re
import sqlite3
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any, Protocol

from .. import reasons
from ..core import instant
from ..core.events import Outcome
from ..core.hands import CannotDo, Deed, Done, Leave, Tool
from ..store import trouble
from .record import Entry, Record

log = logging.getLogger(__name__)

# How many of the last deeds can be taken back, and for how long the user can do that with a word.
_UNDOABLE = 50
_JUST_NOW = 600.0
_STRICT = (Leave.GIVEN, Leave.ASK, Leave.REFUSED)
# The expert has read all its tools before it begins, and there is only so much that it can keep in mind.
_MOST_TOOLS = 24
_MOST_LETTERS = 12_000

_UNDO = re.compile(
    r"((今|いま|さっき|先ほど|直前|最後)の?(操作|やつ|変更)?(を|は)?[、\s]*)?"
    r"((元|もと)に戻し|元通りにし|(取り|とり)消し|取消し|なしにし|(なかった|無かった)ことにし)"
    r"(て|といて)(ください|下さい|くれる|くれますか|もらえる|もらえますか|ほしい|欲しい|ね|よ)*"
    r"|(やっぱり?|今の|さっきの)(は|、)?(なし|無し|ナシ)(で|に|にして)?(ね|よ)?(お願い(します)?)?"
)


class Part(Protocol):
    """One field of what JARVIS can do: the home, this computer …"""

    @property
    def can(self) -> Sequence[str]: ...

    @property
    def cannot(self) -> Sequence[str]: ...

    def grasp(self, text: str) -> Deed | None: ...

    # Whether it is one of our own, which are at hand even if the words don't tell what they are about.
    @property
    def own(self) -> bool: ...

    def concerns(self, text: str) -> bool: ...

    def tools(self) -> Sequence[Tool]: ...

    def surroundings(self) -> str: ...


class Gateway:
    """The hands of JARVIS (see `core.hands.Hands`)."""

    def __init__(
        self,
        record: Record,
        allow: Callable[[], Mapping[str, Leave]],
        *,
        cannot: Sequence[str] = (),
        noted: Callable[[], None] = lambda: None,
    ) -> None:
        self.parts: list[Part] = []
        self.record = record
        self._allow = allow
        # What nothing here can do at all.
        self._cannot = cannot
        self._noted = noted
        self._undo: OrderedDict[int, tuple[Deed, float]] = OrderedDict()

    @property
    def can(self) -> Sequence[str]:
        return [what for part in self.parts for what in part.can]

    @property
    def cannot(self) -> Sequence[str]:
        return [*(what for part in self.parts for what in part.cannot), *self._cannot]

    def grasp(self, text: str) -> Deed | None:
        if _UNDO.fullmatch(text.strip("。、.,!！ ")):
            return self._last_undo()
        if deed := self._grasp(text):
            return deed
        # 「暑いから、冷房をつけて」
        wish = reasons.beside(text)
        return self._grasp(wish) if wish else None

    def _grasp(self, text: str) -> Deed | None:
        for part in self.parts:
            if deed := part.grasp(text):
                return self.guarded(deed)
        return None

    def concerns(self, text: str) -> bool:
        return any(part.concerns(text) for part in self.parts)

    def tools(self, wish: str = "") -> Sequence[Tool]:
        tools = [tool for part in self._fitting(wish) for tool in part.tools()]
        room = _MOST_LETTERS
        for count, tool in enumerate(tools):
            room -= len(tool.about) + len(json.dumps(tool.takes, ensure_ascii=False))
            if count == _MOST_TOOLS or (room < 0 and count):
                log.warning("too many tools at once: %d of %d are offered", count, len(tools))
                tools = tools[:count]
                break
        return [replace(tool, use=self._watched(tool)) for tool in tools]

    def surroundings(self, wish: str = "") -> str:
        return "\n\n".join(text for part in self._fitting(wish) if (text := part.surroundings()))

    def _fitting(self, wish: str) -> list[Part]:
        """The parts that a wish is about. If it does not say, any of our own."""
        meant = {id(part) for part in self.parts if wish and part.concerns(wish)}
        # What has no tools only tells how things are, and that in a few words.
        return [p for p in self.parts if id(p) in meant or (p.own and (not meant or not p.tools()))]

    async def perform(self, deed: Deed, *, wish: str, agreed: bool, late: bool = False) -> Done:
        """Does it, if it may be done, and writes it down."""
        deed = self.guarded(deed)
        if deed.leave is Leave.REFUSED:
            raise CannotDo(instant.NOT_ALLOWED)
        if deed.leave is Leave.ASK and not agreed:
            # Whoever comes here has forgotten to ask.
            log.error("nobody has asked whether to do this: %s", deed.what)
            raise CannotDo("確認が取れていないので、していません。")
        outcome, said = Outcome.FAILED, ""
        done: Done | None = None
        try:
            done = await deed.do()
            outcome, said = Outcome.DONE, done.said
            return done
        except asyncio.CancelledError:
            outcome = Outcome.STOPPED
            raise
        except sqlite3.Error as error:
            log.error("%s: %r", deed.what, error)
            said = trouble(error)
            raise CannotDo(said) from error
        except Exception as why:
            said = str(why)
            raise
        finally:
            if not deed.looks or deed.sends:
                if deed.hushed:
                    wish = said = ""
                number = self.record.add(deed.what, deed.sort, wish, agreed, outcome, said, late)
                self._remember(number, done)
                self._noted()

    def guarded(self, deed: Deed) -> Deed:
        """The same deed with what the user has decided about its kind."""
        if not deed.sort:
            return deed
        # What nobody has decided about takes a yes.
        decided = self._allow().get(deed.sort, Leave.ASK)
        if deed.looks and decided is Leave.ASK:
            # Only what is changed takes one.
            return deed
        # A deed may be of the kind that takes more care than usual.
        return replace(deed, leave=max(deed.leave, decided, key=_STRICT.index))

    def undo_of(self, number: int) -> Deed | None:
        """What takes back a deed in the record, as long as that is possible."""
        return self._undo[number][0] if number in self._undo else None

    def latest(self, count: int = 200) -> list[tuple[Entry, bool]]:
        """What was done, the newest first, and whether it can be taken back."""
        return [(entry, entry.id in self._undo) for entry in self.record.latest(count)]

    def _remember(self, number: int, done: Done | None) -> None:
        if done is None or done.undo is None:
            return

        async def do(undo: Deed = done.undo) -> Done:
            try:
                return await undo.do()
            finally:
                self._undo.pop(number, None)

        self._undo[number] = (self.guarded(replace(done.undo, do=do)), time.monotonic())
        while len(self._undo) > _UNDOABLE:
            self._undo.popitem(last=False)

    def _last_undo(self) -> Deed:
        for deed, at in reversed(self._undo.values()):
            if time.monotonic() - at < _JUST_NOW:
                return deed
            break
        raise CannotDo("元に戻せる操作がありません。")

    def _watched(self, tool: Tool) -> Callable[[Mapping[str, Any]], Any]:
        async def use(filled_in: Mapping[str, Any]) -> Deed | str:
            found = await tool.use(filled_in)
            return found if isinstance(found, str) else self.guarded(found)

        return use
