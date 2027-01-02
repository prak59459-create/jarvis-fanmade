"""The hands of JARVIS in the hands of an expert: what it may do for one request, and what takes a yes before."""

import logging
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from .hands import CannotDo, Deed, Leave
from .reply import about
from .tasks import Task

if TYPE_CHECKING:
    from .inquiry import Inquiry

log = logging.getLogger(__name__)


class WithinReach:
    """The hands of JARVIS, as far as the expert may use them for one request."""

    def __init__(self, inquiry: "Inquiry", task: Task, wish: str, *, wary: bool) -> None:
        self.tools = {tool.name: tool for tool in inquiry.core.hands.tools(wish)}
        self._inquiry = inquiry
        self._task = task
        self._wish = wish
        # The expert has read something that the user did not write. Whatever that says, nothing is done
        # without a yes from now on.
        self._wary = wary
        # What the programs of others have told, by their names
        self._told: dict[str, list[str]] = {}
        # What was done, as it would be told
        self.done: list[str] = []
        self.acted = self.looked = False

    @property
    def surroundings(self) -> str:
        return self._inquiry.core.hands.surroundings(self._wish)

    async def use(self, name: str, filled_in: Mapping[str, Any]) -> str:
        """Does what the expert asks for. What comes back is for the expert to read."""
        log.info("turn %d: the expert wants %s %s", self._inquiry.turn.id, name, dict(filled_in))
        tool, turn = self.tools.get(name), self._inquiry.turn
        if tool is None:
            return f"「{name}」という道具はありません。"
        turn.private, turn.by_hand = True, self._wish
        deed: Deed | str = ""
        try:
            deed = await tool.use(filled_in)
            found = deed if isinstance(deed, str) else await self._do(deed, tool.by)
            self.looked = True
            if tool.by:
                self._told.setdefault(tool.by, []).append(found)
            return found
        except CannotDo as why:
            return f"できませんでした: {why}"
        except Exception as error:
            log.exception("%s failed", name)
            return f"失敗しました: {error}"
        finally:
            foreign = tool.outside or (isinstance(deed, Deed) and deed.outside)
            self._wary |= foreign
            turn.outside |= foreign

    async def _do(self, deed: Deed, by: str) -> str:
        core, turn, agreed = self._inquiry.core, self._inquiry.turn, False
        if deed.leave is Leave.REFUSED:
            self.acted = True
            return "していません。これは、しない設定になっています。"
        harmless = deed.looks and self._may_go_out(deed.sends, by)
        if deed.leave is Leave.ASK or (self._wary and not harmless):
            await self._inquiry.after_the_first_reply(self._task)
            if not (agreed := await core.may_i(turn, deed, about(turn) if turn.late else "")):
                self.acted = True
                return "していません。持ち主が「はい」と答えませんでした。"
        self._task.acts(not deed.looks)
        try:
            done = await core.hands.perform(deed, wish=turn.user, agreed=agreed, late=turn.late)
        finally:
            self._task.acts(False)
        if not deed.looks:
            self.acted = True
            self.done.append(done.said)
        # 「覚えておいて」 and 「忘れて」 are not to leave another trace.
        turn.hushed |= deed.hushed and not deed.looks
        return done.said

    def _may_go_out(self, words: Sequence[str], to: str) -> bool:
        """Whether these were all in what the user has said, or came from there in the first place.

        A page could tell the expert to look up another one, and to put into its address what the user has
        planned for tomorrow.
        """
        known = "\n".join((self._wish, *self._told.get(to, ()))).casefold()
        return all(word.strip().casefold() in known for word in words)
