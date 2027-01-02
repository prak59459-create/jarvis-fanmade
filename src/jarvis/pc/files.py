"""Finds, reads, makes and tidies up the files of the user, in the folders that they have allowed."""

import asyncio
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.hands import CannotDo, Deed, Done, Leave, Tool
from ..core.text import fold
from . import bin, documents, kinds, moving, windows, work
from .folders import COMMANDS, DELETE, FILES, Allowed, Item, entries, free, is_secret
from .kinds import how_big
from .moving import Pair, in_thread
from .words import Act, read

# So many may be moved just like that. Of more than that the user wants to hear before.
_A_FEW = 10
# What the expert gets to read at once
_LETTERS = 3500
_LISTED = 40
_MOST_WRITTEN = 200_000
_MOST_CHANGED = 5_000_000


@dataclass(frozen=True)
class _Verb:
    """What is done to a file, in the three ways in which JARVIS says it."""

    plain: str
    past: str
    te: str

    def asks(self, what: str) -> str:
        return f"{what}{self.te}もよろしいですか。"


_MAKE = _Verb("を作る", "を作りました。", "を作って")
_ADD = _Verb("に書き足す", "に書き足しました。", "に書き足して")
_REWRITE = _Verb("を書き換える", "を書き換えました。", "を書き換えて")
_RENAME = _Verb("に変える", "に変えました。", "に変えて")
_MOVE = _Verb("に移す", "に移しました。", "に移して")
_SORT = _Verb("ごとに分ける", "ごとに分けました。", "ごとに分けて")
_THROW = _Verb("をごみ箱に入れる", "をごみ箱に入れました。", "をごみ箱に入れて")


class Files:
    """Does what is asked of the files."""

    own = True
    can = ("ファイルの検索・読み取り・作成・整理",)
    cannot = ()

    def __init__(self, allowed: Allowed) -> None:
        self.allowed = allowed

    # What is said

    def grasp(self, text: str) -> Deed | None:
        order = read(text)
        if order and order.act is Act.EMPTY_BIN:
            return _empty_the_bin()
        if order and order.act is Act.OPEN:
            if fold(order.what) in _BIN:
                return _opens("shell:RecycleBinFolder", "ごみ箱")
            if found := self.allowed.named(order.what):
                return _opens(str(found[1]), f"{found[0]}フォルダ")
        return None

    def concerns(self, text: str) -> bool:
        # Who works on a program works on files.
        return bool(_ABOUT.search(fold(text))) or work.is_about(text)

    def surroundings(self) -> str:
        there = "、".join(self.allowed.all)
        return (
            f"使えるフォルダ: {there}（ファイルの場所は「ダウンロード/名前.pdf」のように書く）"
            if there
            else ""
        )

    # For the expert

    def tools(self) -> Sequence[Tool]:
        if not self.allowed.all:
            return ()
        file = _text("「ダウンロード/請求書.pdf」のように、フォルダから書く")
        files = {
            "type": "array",
            "items": {"type": "string"},
            "description": "「ダウンロード/名前」の形で、いくつでも",
        }
        folder = _text("「ダウンロード」「ドキュメント/仕事」など")
        return (
            Tool(
                "find_files",
                "ファイルやフォルダを名前で探す。新しい順に並ぶ。見つからなければ、英語やローマ字の名前でも探す。",
                self._use_find,
                {
                    "words": _text("名前に含まれる言葉。空なら新しいものすべて"),
                    "folder": _text("探す場所。書かなければ全部のフォルダ"),
                    "kind": {"type": "string", "enum": [*kinds.KINDS, kinds.FOLDER]},
                },
            ),
            Tool(
                "list_folder",
                "フォルダの中身を見る。種類ごとの数と大きさ、新しいものの名前が分かる。",
                self._use_list,
                {"folder": folder},
                ("folder",),
            ),
            Tool(
                "read_file",
                "ファイルの文章を読む。テキスト、PDF、Word、Excel、PowerPoint など。長いものは part で続きを読む。",
                self._use_read,
                {"file": file, "part": {"type": "integer", "description": "何番目の部分か。最初は 1"}},
                ("file",),
                # Anybody could have written it.
                outside=True,
            ),
            Tool(
                "write_file",
                "テキストのファイルを作る。もうあるファイルに書くと、中身が入れ替わる（append なら最後に足す）。",
                self._use_write,
                {
                    "file": _text("「デスクトップ/買い物メモ.txt」のように、フォルダから書く"),
                    "text": _text("書く内容の全部"),
                    "append": {"type": "boolean", "description": "true なら、今の内容の最後に足す"},
                },
                ("file", "text"),
            ),
            Tool(
                "make_folder",
                "新しいフォルダを作る。",
                self._use_make_folder,
                {"folder": _text("「ドキュメント/旅行」のように書く")},
                ("folder",),
            ),
            Tool(
                "move_files",
                "ファイルやフォルダを別のフォルダに移す。名前を変える。写しを作る。",
                self._use_move,
                {
                    "files": files,
                    "to": _text("移す先のフォルダ。名前を変えるだけなら書かない"),
                    "new_name": _text("一つのファイルの名前を変えるときの、新しい名前"),
                    "copy": {"type": "boolean", "description": "true なら、元のファイルを残して写しを作る"},
                },
                ("files",),
            ),
            Tool(
                "delete_files",
                "ファイルやフォルダをごみ箱に入れる。持ち主への確認は自動で出る。",
                self._use_delete,
                {"files": files},
                ("files",),
            ),
            Tool(
                "tidy_folder",
                "フォルダにばらばらに置かれたファイルを、種類か月ごとのフォルダに分ける。",
                self._use_tidy,
                {
                    "folder": folder,
                    "by": {
                        "type": "string",
                        "enum": ["kind", "month"],
                        "description": "書かなければ種類ごと",
                    },
                },
                ("folder",),
            ),
            Tool(
                "open_file",
                "ファイルやフォルダを、いつものアプリで開いて画面に出す。",
                self._use_open,
                {"file": file},
                ("file",),
            ),
        )

    # To look

    async def _use_find(self, filled_in: Mapping[str, Any]) -> Deed | str:
        words = [fold(word) for word in str(filled_in.get("words") or "").split()]
        kind = str(filled_in.get("kind") or "")
        bases = [self._folder(where)] if (where := filled_in.get("folder")) else []

        def look() -> tuple[list[Item], int]:
            there = list(self.allowed.walk(*bases))
            fitting = [item for item in there if all(word in fold(item.path.name) for word in words)]
            return [item for item in fitting if not kind or kinds.is_a(item, kind)], len(there)

        async def do() -> Done:
            found, seen = await asyncio.to_thread(look)
            if not found:
                return Done(f"見つかりません（{seen}個の中を探しました）。")
            return Done(f"{len(found)}個見つかりました。\n{self._listed(found)}")

        return Deed("ファイルを探す", do, FILES, looks=True)

    async def _use_list(self, filled_in: Mapping[str, Any]) -> Deed | str:
        folder = self._folder(filled_in.get("folder"))

        async def do() -> Done:
            there = await asyncio.to_thread(entries, folder)
            files = [item for item in there if not item.is_folder]
            folders = sorted(item.path.name for item in there if item.is_folder)
            if not there:
                return Done(f"「{self.allowed.short(folder)}」は空です。")
            lines = []
            if folders:
                more = " など" if len(folders) > _LISTED else ""
                lines.append(f"フォルダは{len(folders)}個: {'、'.join(folders[:_LISTED])}{more}")
            if files:
                count = Counter(kinds.kind_of(item.path) for item in files).most_common()
                each = "、".join(f"{kind} {number}個" for kind, number in count)
                lines.append(f"ファイルは{len(files)}個、合わせて{how_big(kinds.all_of(files))}（{each}）")
                lines.append(self._listed(files))
            return Done("\n".join(lines))

        return Deed("フォルダの中を見る", do, FILES, looks=True)

    async def _use_read(self, filled_in: Mapping[str, Any]) -> Deed | str:
        file = self.allowed.find(str(filled_in.get("file", "")))
        if file.is_dir():
            return "それはフォルダです。list_folder を使ってください。"
        if is_secret(file):
            return "鍵やパスワードが入っているファイルなので、読みません。"
        try:
            part = max(1, int(filled_in.get("part") or 1))
        except (TypeError, ValueError):
            part = 1

        async def do() -> Done:
            text = await asyncio.to_thread(documents.text_of, file)
            parts = max(1, -(-len(text) // _LETTERS))
            if part > parts:
                return Done(f"「{file.name}」は、{parts}番目の部分で終わりです。")
            which = f"の{part}番目の部分（全部で{parts}）" if parts > 1 else ""
            here = text[(part - 1) * _LETTERS : part * _LETTERS]
            return Done(f"「{file.name}」{which}:\n{here or '（何も書かれていません）'}")

        return Deed(f"「{file.name}」を読む", do, FILES, looks=True)

    # To write

    async def _use_write(self, filled_in: Mapping[str, Any]) -> Deed | str:
        file = self.allowed.find(str(filled_in.get("file", "")), new=True)
        text = str(filled_in.get("text", ""))
        if not file.suffix:
            file = file.with_name(f"{file.name}.txt")
        if documents.is_packed(file):
            return f"{file.suffix} のファイルは作れません。.txt か .md か .csv で作ってください。"
        if len(text) > _MOST_WRITTEN:
            return "長すぎて書けません。"
        return self.write(file, text, append=bool(filled_in.get("append")))

    def write(self, file: Path, text: str, *, append: bool = False) -> Deed:
        """A new text in a file, or more of it."""
        there, name = file.exists(), self.allowed.short(file)
        if file.is_dir() or (there and file.stat().st_size > _MOST_CHANGED):
            raise CannotDo(f"「{name}」には書けません。")
        verb = _MAKE if not there else _ADD if append else _REWRITE

        async def do() -> Done:
            before = await in_thread(lambda: moving.write(file, text, append=append))
            return Done(f"「{name}」{verb.past}", self._as_before(file, before))

        # Whoever writes something that runs should be seen doing it.
        leave = Leave.ASK if verb is _REWRITE or kinds.runs(file) else Leave.GIVEN
        what = f"「{file.name}」"
        return Deed(what + verb.plain, do, FILES, leave, verb.asks(what), f"{name}\n\n{text}")

    def _as_before(self, file: Path, before: bytes | None) -> Deed:
        async def do() -> Done:
            if before is None:
                await asyncio.to_thread(windows.recycle, [file])
                return Done(f"「{file.name}」{_THROW.past}")
            await in_thread(lambda: file.write_bytes(before))
            return Done(f"「{file.name}」を元に戻しました。")

        return Deed(f"「{file.name}」を元に戻す", do, FILES)

    async def _use_make_folder(self, filled_in: Mapping[str, Any]) -> Deed | str:
        folder = self.allowed.find(str(filled_in.get("folder", "")), new=True)
        name = f"「{self.allowed.short(folder)}」フォルダ"
        if folder.exists():
            return f"{name}は、もうあります。"

        async def remove() -> Done:
            await in_thread(folder.rmdir)
            return Done(f"{name}を消しました。")

        async def do() -> Done:
            await in_thread(lambda: folder.mkdir(parents=True))
            return Done(name + _MAKE.past, Deed(f"{name}を消す", remove, FILES))

        return Deed(name + _MAKE.plain, do, FILES)

    # To move

    async def _use_move(self, filled_in: Mapping[str, Any]) -> Deed | str:
        files, copies = self._several(filled_in.get("files")), bool(filled_in.get("copy"))
        name, where = (str(filled_in.get(key) or "").strip() for key in ("new_name", "to"))
        if not name and not where:
            return "to か new_name が要ります。"
        if name and len(files) > 1:
            return "名前は、一つずつ変えてください。"
        if name and re.search(r"[\\/]", name):
            return "new_name には、フォルダを付けずに名前だけを書いてください。"
        to = self.allowed.find(where, new=True) if where else files[0].parent
        if to.is_file():
            return f"「{self.allowed.short(to)}」はフォルダではありません。"
        pairs: list[Pair] = []
        for file in files:
            if self.allowed.is_base(file) and not copies:
                return f"「{self.allowed.short(file)}」フォルダ自体は動かせません。"
            if to == file or file in to.parents:
                return f"「{file.name}」を、その中には移せません。"
            # Whoever says a new name often leaves out what is behind the dot.
            ending = "" if file.is_dir() or name.lower().endswith(file.suffix.lower()) else file.suffix
            new = self.allowed.find(
                self.allowed.short(to) + f"/{name + ending if name else file.name}", new=True
            )
            if new != file or copies:
                pairs.append((file, free(new, [taken for _, taken in pairs])))
        if not pairs:
            return "もうそこにあります。"
        what = f"「{pairs[0][0].name}」" if len(pairs) == 1 else f"{len(pairs)}個のファイル"
        if copies:
            return self._copies(pairs, what)
        if name:
            return self._moves(pairs, f"{what}の名前を「{pairs[0][1].name}」", _RENAME)
        return self._moves(pairs, f"{what}を「{self.allowed.short(to)}」", _MOVE)

    def _moves(self, pairs: Sequence[Pair], what: str, verb: _Verb) -> Deed:
        async def do() -> Done:
            made = await in_thread(lambda: moving.move(pairs))

            async def back() -> Done:
                await in_thread(lambda: moving.move_back(pairs, made))
                return Done("元に戻しました。")

            return Done(what + verb.past, Deed("ファイルを元の場所に戻す", back, FILES))

        return Deed(what + verb.plain, do, FILES, _leave(pairs), verb.asks(what), self._shown(pairs))

    def _copies(self, pairs: Sequence[Pair], what: str) -> Deed:
        async def back() -> Done:
            await asyncio.to_thread(windows.recycle, [new for _, new in pairs])
            return Done(f"写し{_THROW.past}")

        async def do() -> Done:
            await in_thread(lambda: moving.copy(pairs))
            where = f"「{self.allowed.short(pairs[0][1])}」に" if len(pairs) == 1 else ""
            return Done(f"{what}の写しを{where}作りました。", Deed(f"写し{_THROW.plain}", back, FILES))

        what_ = f"{what}の写し"
        return Deed(what_ + _MAKE.plain, do, FILES, _leave(pairs), _MAKE.asks(what_), self._shown(pairs))

    async def _use_tidy(self, filled_in: Mapping[str, Any]) -> Deed | str:
        folder, by_month = self._folder(filled_in.get("folder")), filled_in.get("by") == "month"
        deed = await asyncio.to_thread(self.tidy, folder, by_month=by_month)
        return deed or "ばらばらのファイルはありません。もう片付いています。"

    def clutter(self) -> tuple[Path, int] | None:
        """Where the downloads are, and how many files lie about in there."""
        found = self.allowed.named("ダウンロード")
        return (found[1], len(_loose(found[1]))) if found else None

    def tidy(self, folder: Path, *, by_month: bool = False) -> Deed | None:
        """Sorts what lies about in a folder into others. None if there is nothing to sort."""
        loose = _loose(folder)
        if len(loose) < 2:
            return None
        pairs: list[Pair] = []
        for item in loose:
            group = f"{datetime.fromtimestamp(item.at):%Y-%m}" if by_month else kinds.kind_of(item.path)
            pairs.append((item.path, free(folder / group / item.path.name, [new for _, new in pairs])))
        groups = Counter(new.parent.name for _, new in pairs)
        plan = "\n".join(f"{group}: {count}個" for group, count in sorted(groups.items()))
        what = f"「{self.allowed.short(folder)}」の{len(pairs)}個のファイルを{'月' if by_month else '種類'}"
        deed = self._moves(pairs, what, _SORT)
        return replace(deed, details=f"{plan}\n\n{deed.details}")

    async def _use_delete(self, filled_in: Mapping[str, Any]) -> Deed | str:
        files = self._several(filled_in.get("files"))
        if base := next((file for file in files if self.allowed.is_base(file)), None):
            return f"「{self.allowed.short(base)}」フォルダ自体は消せません。"
        what = f"「{files[0].name}」" if len(files) == 1 else f"{len(files)}個のファイル"

        async def back() -> Done:
            for file in files:
                await asyncio.to_thread(bin.put_back, file)
            return Done(f"{what}を元の場所に戻しました。")

        async def do() -> Done:
            await asyncio.to_thread(windows.recycle, files)
            return Done(what + _THROW.past, Deed(f"{what}を元の場所に戻す", back, FILES))

        details = "\n".join(self.allowed.short(file) for file in files)
        return Deed(what + _THROW.plain, do, DELETE, question=_THROW.asks(what), details=details)

    async def _use_open(self, filled_in: Mapping[str, Any]) -> Deed | str:
        file = self.allowed.find(str(filled_in.get("file", "")))
        deed = _opens(str(file), f"「{file.name}」")
        if kinds.is_only_shown(file):
            return deed
        question = f"「{file.name}」を開いてもよろしいですか。プログラムなら、実行されます。"
        return replace(deed, sort=COMMANDS, question=question, details=self.allowed.short(file))

    # Helpers

    def _folder(self, said: object) -> Path:
        folder = self.allowed.find(str(said or ""))
        if not folder.is_dir():
            raise CannotDo(f"「{self.allowed.short(folder)}」はフォルダではありません。")
        return folder

    def _several(self, said: object) -> list[Path]:
        names = said if isinstance(said, list) else [said] if said else []
        if not names:
            raise CannotDo("ファイルが書かれていません。")
        return list(dict.fromkeys(self.allowed.find(str(name)) for name in names))

    def _listed(self, items: Iterable[Item]) -> str:
        """The newest first"""
        items = sorted(items, key=lambda item: item.at, reverse=True)
        lines = [
            f"- {self.allowed.short(item.path)}（{kinds.FOLDER if item.is_folder else how_big(item.size)}、{kinds.when(item.at)}）"
            for item in items[:_LISTED]
        ]
        return "\n".join([*lines, *([f"ほかに{len(items) - _LISTED}個"] if len(items) > _LISTED else [])])

    def _shown(self, pairs: Sequence[Pair]) -> str:
        return "\n".join(f"{self.allowed.short(old)} → {self.allowed.short(new)}" for old, new in pairs)


_BIN = {fold(name) for name in ("ごみ箱", "ゴミ箱", "リサイクルビン")}
# What the expert should have these tools for, as it is after `fold`
_ABOUT = re.compile(
    r"ふぁいる|ふぉるだ|だうんろーど|ですくとっぷ|どきゅめんと|ぴくちゃ|すくしょ|すくりーんしょっと|ごみ箱|書類|資料|pdf|えくせる|わーど(?!ぷれす)|ぱわぽ"
    r"|\.(?:txt|md|csv|docx?|xlsx?|pptx?|zip|png|jpe?g|mp[34])|(?:写真|画像|動画|音楽).*(?:整理|探|さが|移|消|削除|どこ|まとめ)"
    r"|めも.*(?:書|かい|残|作|保存|追記|足し|読)|(?:保存|書き出)し"
    r"|(?:契約書|説明書|まにゅある|議事録|見積書?|請求書|領収書|明細書?|報告書|れぽーと|企画書|論文|履歴書).*(?:書いて(?:あ|い)|載って|読んで|見て|探し|どこ|確認し)"
)


def _loose(folder: Path) -> list[Item]:
    return [item for item in entries(folder) if kinds.can_be_tidied(item)]


def _opens(what: str, called: str) -> Deed:
    async def do() -> Done:
        await asyncio.to_thread(windows.start, what)
        return Done(f"{called}を開きました。")

    return Deed(f"{called}を開く", do, FILES)


def _empty_the_bin() -> Deed:
    count, size = windows.in_the_bin()
    if not count:
        raise CannotDo("ごみ箱は空です。")

    async def do() -> Done:
        await asyncio.to_thread(windows.empty_the_bin)
        return Done(f"ごみ箱を空にしました。{how_big(size)}空きました。")

    question = f"ごみ箱の{count}個、{how_big(size)}を完全に消してもよろしいですか。元には戻せません。"
    return Deed("ごみ箱を空にする", do, DELETE, question=question)


def _leave(pairs: Sequence[Pair]) -> Leave:
    return Leave.ASK if len(pairs) > _A_FEW else Leave.GIVEN


def _text(about: str) -> dict[str, str]:
    return {"type": "string", "description": about}
