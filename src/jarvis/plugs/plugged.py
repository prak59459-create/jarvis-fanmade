"""One program with tools, as the gateway offers it to the expert.

Nothing it says is trusted: its tools take a yes until the user has decided
otherwise, and whatever they find is read as something that a stranger wrote.
"""

import json
import re
import unicodedata
from collections.abc import Iterator, Mapping, Sequence
from functools import partial
from typing import Any

from ..core.hands import Deed, Done, Leave, Tool
from .book import Plug
from .line import Known, Line, Status

# How the names of well-known services are said. Speech recognition writes them in katakana.
_SPOKEN = {
    "notion": "ノーション",
    "github": "ギットハブ ギッハブ",
    "gitlab": "ギットラボ",
    "slack": "スラック",
    "discord": "ディスコード",
    "line": "ライン",
    "gmail": "ジーメール gメール",
    "google": "グーグル",
    "drive": "ドライブ",
    "calendar": "カレンダー",
    "spotify": "スポティファイ",
    "youtube": "ユーチューブ",
    "todoist": "トゥードゥーイスト トドイスト",
    "ticktick": "ティックティック",
    "trello": "トレロ",
    "asana": "アサナ",
    "linear": "リニア",
    "jira": "ジラ",
    "confluence": "コンフルエンス",
    "sentry": "セントリー",
    "figma": "フィグマ",
    "canva": "キャンバ",
    "dropbox": "ドロップボックス",
    "obsidian": "オブシディアン",
    "evernote": "エバーノート",
    "zapier": "ザピアー",
    "blender": "ブレンダー",
    "unity": "ユニティ",
    "steam": "スチーム",
    "minecraft": "マインクラフト マイクラ",
    "roblox": "ロブロックス",
    "amazon": "アマゾン",
    "stripe": "ストライプ",
    "supabase": "スーパベース",
    "cloudflare": "クラウドフレア",
}


class Plugged:
    own = False

    def __init__(self, line: Line) -> None:
        self.line = line
        self._called = called(line.plug)

    def become(self, plug: Plug) -> None:
        """The user has decided something else about the same program."""
        self.line.plug = plug
        self._called = called(plug)

    @property
    def name(self) -> str:
        return self.line.plug.name

    @property
    def can(self) -> Sequence[str]:
        return (f"{self.name} の操作",) if self.line.status is Status.READY else ()

    @property
    def cannot(self) -> Sequence[str]:
        if self.line.status is Status.READY:
            return ()
        return (f"{self.name} の操作（今はつながっていません。{self.line.why}）",)

    def grasp(self, text: str) -> Deed | None:
        # What its tools are good for nobody here knows. The expert reads that.
        return None

    def concerns(self, text: str) -> bool:
        text = _folded(text)
        return any(word in text for word in self._called)

    def surroundings(self) -> str:
        return ""

    def tools(self) -> Sequence[Tool]:
        if self.line.status is not Status.READY:
            return ()
        begins = re.sub(r"[^A-Za-z0-9]+", "_", self.name).strip("_") or "tools"
        return [
            Tool(
                f"{begins}__{re.sub(r'[^A-Za-z0-9_-]', '_', known.name)}"[:64],
                f"{self.name}: {known.about}",
                partial(self._use, known, leave),
                known.takes,
                known.needs,
                outside=True,
                by=self.name,
            )
            for known in self.line.tools
            if (leave := self.line.plug.leave(known.name, known.print)) is not Leave.REFUSED
        ]

    async def _use(self, known: Known, leave: Leave, filled_in: Mapping[str, Any]) -> Deed | str:
        async def do() -> Done:
            return Done(await self.line.use(known, filled_in))

        short = "、".join(f"{name}: {_line(value, 40)}" for name, value in filled_in.items())
        what = f"{self.name} の「{known.title}」を使う"
        return Deed(
            f"{what}（{short}）" if short else what,
            do,
            leave=leave,
            question=f"{self.name} の「{known.title}」を使ってもよろしいですか。",
            details="\n".join(f"{name}: {_line(value, 400)}" for name, value in filled_in.items()),
            looks=known.reads,
            outside=True,
            sends=tuple(_words_in(filled_in)) or ("",),
        )


def called(plug: Plug) -> frozenset[str]:
    """What the user may call it."""
    parts = [part for part in re.split(r"[\s_-]+", _folded(plug.name)) if len(part) > 2 or not part.isascii()]
    spoken = [word for part in parts for word in _SPOKEN.get(part, "").split()]
    return frozenset((*parts, *spoken, *(_folded(word) for word in plug.words if word.strip())))


def _folded(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().replace(" ", "")


def _line(value: Any, letters: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())
    return text if len(text) <= letters else f"{text[:letters]}…（全部で {len(text)} 文字）"


def _words_in(value: Any) -> Iterator[str]:
    """All text in what the expert has filled in."""
    match value:
        case str():
            yield value
        case Mapping():
            for inside in value.values():
                yield from _words_in(inside)
        case list() | tuple():
            for inside in value:
                yield from _words_in(inside)
