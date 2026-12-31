"""Keeps the library in step with the folders of documents that the user has chosen."""

import asyncio
import logging
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.hands import CannotDo, Deed, Done, Tool
from ..pc import documents
from ..pc.folders import FILES, Allowed, Item, is_secret
from .library import WORTH_READING, Library, Sort, passages

log = logging.getLogger(__name__)

# What people write. Programs and tables full of numbers would only be in the way.
_KINDS = (".txt", ".md", ".html", ".htm", ".pdf", ".docx", ".pptx", ".xlsx")
_MOST_BYTES = 20_000_000
# Of one document, and of all of them
_MOST_PASSAGES, _MOST_DOCUMENTS = 300, 3000
# How long it may take to look through the folders
_LIMIT = 60.0
_DOCUMENTS = re.compile(
    r"書類|資料|文書|文献|説明書|マニュアル|手引|規約|規則|規程|規定|契約|議事録|報告書|レポート|企画書|見積|請求書|領収書|明細|論文|履歴書"
    r"|(?:何て|なんて|どう|どこに|何と)(?:書い|載っ)て|書いて(?:ある|あった|いた|ない)|載って(?:る|い|た)"
)


class Shelves:
    """The documents of the user, as one of the hands of JARVIS."""

    own = True
    cannot: Sequence[str] = ()

    def __init__(self, library: Library, chosen: Callable[[], Sequence[str]], own: Path) -> None:
        self._library = library
        self._chosen = chosen
        self._allowed = Allowed(chosen, own)
        # What is to be taken in, and what of it can't be read, in the state in which that was found out
        self._left: list[Item] | None = None
        self._unreadable: dict[str, str] = {}

    # Taking them in

    async def look(self) -> None:
        """Finds out what is new, what has changed, and what is gone."""
        there = {str(item.path): item for item in await asyncio.to_thread(lambda: list(self._walk()))}
        known = self._library.stamps(Sort.FILE)
        if gone := [place for place in known if place not in there]:
            self._library.drop(Sort.FILE, gone)
        known |= self._unreadable
        self._left = [item for place, item in there.items() if known.get(place) != _stamp(item)]
        if self._left or gone:
            log.info("documents: %d, new or changed: %d, gone: %d", len(there), len(self._left), len(gone))

    async def take_next(self) -> bool:
        """Takes in one document. False if there is none left."""
        if not self._left:
            return False
        item = self._left[0]
        place = str(item.path)
        try:
            text = await asyncio.to_thread(documents.text_of, item.path)
            pieces = passages(text)[:_MOST_PASSAGES]
        except CannotDo as why:
            log.info("%s", why)
            self._unreadable[place] = _stamp(item)
        else:
            title = self._allowed.short(item.path)
            self._library.put(Sort.FILE, place, title, pieces, stamp=_stamp(item), at=item.at)
        self._left = self._left[1:]
        return True

    @property
    def count(self) -> int:
        """How many documents can be looked up by now."""
        return self._library.count(Sort.FILE)

    @property
    def left(self) -> int:
        """How many are still to be read."""
        return len(self._left or ())

    def _walk(self) -> Iterator[Item]:
        if not self._chosen():
            return
        found = 0
        for item in self._allowed.walk(limit=_LIMIT):
            wanted = item.path.suffix.lower() in _KINDS and 0 < item.size <= _MOST_BYTES
            if item.is_folder or not wanted or is_secret(item.path) or item.path.name.startswith("~$"):
                continue
            found += 1
            if found > _MOST_DOCUMENTS:
                log.warning("more documents than %d", _MOST_DOCUMENTS)
                return
            yield item

    # Looking something up in them

    @property
    def can(self) -> Sequence[str]:
        return ("持ち主の書類の中を調べること",) if self.count else ()

    def grasp(self, text: str) -> Deed | None:
        return None

    def concerns(self, text: str) -> bool:
        return bool(_DOCUMENTS.search(text)) and self.count > 0

    def surroundings(self) -> str:
        return ""

    def tools(self) -> Sequence[Tool]:
        if not self.count:
            return ()
        about = "探したいこと。知りたいことを、書類に書いてありそうな言葉で書く。"
        return (
            Tool(
                "search_documents",
                "持ち主の書類（規則、説明書、契約、メモなど）の中から、書いてあるところを探す。ファイルの名前が分からなくてもよい。",
                self._search,
                {"about": {"type": "string", "description": about}},
                ("about",),
                outside=True,
            ),
        )

    async def _search(self, filled_in: Mapping[str, Any]) -> Deed | str:
        about = str(filled_in.get("about", "")).strip()
        if not about:
            return "about に、探したいことを書いてください。"

        async def do() -> Done:
            found = await self._library.find(about, (Sort.FILE,), 5)
            fitting = [passage for passage in found if passage.fit >= WORTH_READING]
            if not fitting:
                return Done(f"「{about}」について書いてある書類は見つかりませんでした。")
            return Done("\n\n".join(f"【{one.title}】\n{one.text}" for one in fitting))

        return Deed("書類の中を探す", do, FILES, looks=True, outside=True)


def _stamp(item: Item) -> str:
    return f"{item.at:.0f} {item.size}"
