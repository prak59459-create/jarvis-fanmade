"""Helps with programs that the user writes: looks through the code, changes it, and runs commands."""

import asyncio
import os
import re
import sys
from collections.abc import Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

import psutil

from .. import keys, winjob
from ..core.hands import CannotDo, Deed, Done, Leave, Tool
from ..core.text import fold
from . import documents, windows
from .folders import COMMANDS, FILES, Allowed, is_secret
from .moving import in_thread

# A command that takes longer than this is ended.
_LIMIT = 120.0
_LETTERS = 3500
_MOST_LINES = 40
_MOST_BYTES = 1_000_000


def is_about(text: str) -> bool:
    """Whether somebody speaks of a program that they are writing."""
    return bool(_ABOUT.search(fold(text)))


class Work:
    """The tools of somebody who writes programs. They are only at hand when that is what it is about."""

    own = False
    can = ("プログラムの開発の手伝い（コードの検索・変更・コマンドの実行）",)
    cannot = ()

    def __init__(self, allowed: Allowed) -> None:
        self._allowed = allowed

    def grasp(self, text: str) -> Deed | None:
        return None

    def concerns(self, text: str) -> bool:
        return is_about(text)

    def surroundings(self) -> str:
        return ""

    def tools(self) -> Sequence[Tool]:
        if not self._allowed.all:
            return ()
        folder = _text("「ドキュメント/myapp」のような、プロジェクトのフォルダ")
        return (
            Tool(
                "search_code",
                "フォルダの中のコードや文章から、言葉を含む行を探す。",
                self._use_search,
                {"folder": folder, "words": _text("探す文字（大文字と小文字は区別しない）")},
                ("folder", "words"),
                outside=True,
            ),
            Tool(
                "edit_file",
                "コードや文章のファイルの一部を書き換える。先に read_file で今の内容を確かめる。",
                self._use_edit,
                {
                    "file": _text("「ドキュメント/myapp/main.py」のように書く"),
                    "old": _text("今ある部分。ファイルの中で一か所に決まる長さで、そのまま写す"),
                    "new": _text("代わりに書く内容"),
                },
                ("file", "old", "new"),
            ),
            Tool(
                "git_state",
                "Git のリポジトリの今のブランチ、変更されたファイル、差分、最近のコミットを見る。",
                self._use_git,
                {"folder": folder},
                ("folder",),
                outside=True,
            ),
            Tool(
                "run_command",
                f"フォルダでコマンドを実行して、出力を読む。テストやビルドや git commit など。{_LIMIT:.0f}秒で止まる。"
                "Windows のコマンドプロンプトの書き方で書く。持ち主への確認は自動で出る。",
                self._use_run,
                {"folder": folder, "command": _text("「python -m pytest」「npm run build」など")},
                ("folder", "command"),
                outside=True,
            ),
        )

    async def _use_search(self, filled_in: Mapping[str, Any]) -> Deed | str:
        folder, words = self._folder(filled_in), str(filled_in.get("words") or "")
        if not words.strip():
            return "words に、探す文字を書いてください。"

        def look() -> str:
            found: list[str] = []
            for item in self._allowed.walk(folder, limit=8):
                if item.is_folder or item.size > _MOST_BYTES or is_secret(item.path):
                    continue
                try:
                    raw = item.path.read_bytes()
                except OSError:
                    continue
                if not documents.looks_like_text(raw[:4096]):
                    continue
                where = item.path.relative_to(folder).as_posix()
                for number, line in enumerate(documents.decoded(raw).splitlines(), 1):
                    if words.lower() in line.lower():
                        found.append(f"{where}:{number}: {line.strip()[:160]}")
                        if len(found) == _MOST_LINES:
                            return "\n".join([*found, "（ほかにもあります）"])
            return "\n".join(found) or "見つかりません。"

        async def do() -> Done:
            return Done(await asyncio.to_thread(look))

        return Deed(f"「{folder.name}」の中を探す", do, FILES, looks=True)

    async def _use_edit(self, filled_in: Mapping[str, Any]) -> Deed | str:
        file = self._allowed.find(str(filled_in.get("file", "")))
        old, new = (str(filled_in.get(key) or "").replace("\r\n", "\n") for key in ("old", "new"))
        if documents.is_packed(file) or is_secret(file) or file.is_dir() or file.stat().st_size > _MOST_BYTES:
            return "この種類のファイルは書き換えられません。"
        raw = await in_thread(file.read_bytes)
        text = (
            raw.decode("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8", "strict")
            if _is_utf8(raw)
            else ""
        )
        if not text:
            return "UTF-8 で書かれたファイルだけを書き換えられます。"
        line = "\r\n" if "\r\n" in text else "\n"
        times = text.replace("\r\n", "\n").count(old) if old else 0
        if times != 1:
            return f"old の部分は、ファイルの中に{times}か所あります。一か所に決まるように、長めに写してください。"
        after = text.replace("\r\n", "\n").replace(old, new).replace("\n", line).encode()
        whole = b"\xef\xbb\xbf" + after if raw.startswith(b"\xef\xbb\xbf") else after

        async def back() -> Done:
            await in_thread(lambda: file.write_bytes(raw))
            return Done(f"「{file.name}」を元に戻しました。")

        async def do() -> Done:
            if await in_thread(file.read_bytes) != raw:
                raise CannotDo(f"「{file.name}」が、その間に書き換えられました。もう一度読んでください。")
            await in_thread(lambda: file.write_bytes(whole))
            return Done(f"「{file.name}」を書き換えました。", Deed(f"「{file.name}」を元に戻す", back, FILES))

        shown = "\n".join(
            [*(f"- {row}" for row in old.splitlines()), *(f"+ {row}" for row in new.splitlines())]
        )
        what = f"「{file.name}」を書き換える"
        question = f"「{file.name}」を書き換えてもよろしいですか。"
        return Deed(what, do, FILES, Leave.ASK, question, f"{self._allowed.short(file)}\n\n{shown}")

    async def _use_git(self, filled_in: Mapping[str, Any]) -> Deed | str:
        folder = self._folder(filled_in)

        async def do() -> Done:
            told = []
            for title, arguments in _GIT.items():
                code, said = await run(["git", *_GIT_ALONE, *arguments], folder, limit=20)
                if code:
                    raise CannotDo(
                        "ここは Git のリポジトリではありません。" if "not a git" in said else said[-300:]
                    )
                told.append(f"[{title}]\n{said.strip()[:_LETTERS] or 'なし'}")
            return Done("\n\n".join(told)[: 2 * _LETTERS])

        return Deed(f"「{folder.name}」の変更を見る", do, FILES, looks=True)

    async def _use_run(self, filled_in: Mapping[str, Any]) -> Deed | str:
        folder, command = self._folder(filled_in), str(filled_in.get("command") or "").strip()
        if not command or "\n" in command:
            return "command に、一行のコマンドを書いてください。"

        async def do() -> Done:
            code, said = await run(command, folder, limit=_LIMIT)
            if code is None:
                how = f"{_LIMIT:.0f}秒たっても終わらないので、止めました"
            else:
                how = f"失敗しました（終了コード {code}）" if code else "成功しました"
            said = said.strip()
            cut = "…" if len(said) > _LETTERS else ""
            return Done(f"コマンドは{how}。出力:\n{cut}{said[-_LETTERS:] or '（なし）'}")

        question = "次のコマンドを実行してもよろしいですか。"
        details = f"場所: {folder}\n\n{command}"
        return Deed("コマンドを実行する", do, COMMANDS, question=question, details=details)

    def _folder(self, filled_in: Mapping[str, Any]) -> Path:
        folder = self._allowed.find(str(filled_in.get("folder") or ""))
        return folder if folder.is_dir() else folder.parent


# A repository can name programs that are run when somebody looks at it. None of them is.
_GIT_ALONE = ("--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false", "--no-pager")
_NO_HELPERS = ("--no-ext-diff", "--no-textconv")
_GIT = {
    "ブランチと変更": ("status", "--short", "--branch", "--ignore-submodules=all"),
    "まだコミットしていない差分": ("diff", *_NO_HELPERS, "--ignore-submodules=all", "HEAD"),
    "最近のコミット": ("log", "-8", "--format=%h %ad %s", "--date=short"),
}

# As it is after `fold`
_ABOUT = re.compile(
    r"(?:そーす)?こーど(?!れす|ばんど)|ぷろぐら[まむ](?!の(?:開始|予約))|りぽじとり|(?<![a-z])git|こみっと|ぶらんち|ぷるりく|ぷっしゅ|まーじ"
    r"|てすとを?(?:回|まわ|実行|走ら|通)|びるど|でばっぐ|でぷろい|ばぐ(?:を|が|の|って)|すくりぷと|こまんど|python|ぱいそん|javascript|typescript|npm|cargo|pip"
    r"|関数|めそっど|くらす(?:を|の|が)|変数|こんぱい|りふぁくた|すたっくとれーす|とれーすばっく|\.(?:py|js|ts|tsx|rs|go|cs|cpp|java|swift|html|css|json|lua)(?![a-z])"
)


async def run(command: str | Sequence[str], folder: Path, *, limit: float) -> tuple[int | None, str]:
    """How a command ended, and what it said. If it takes longer than `limit` seconds, it is ended: None.

    A string goes through the shell. All that it has started ends with it.
    """
    # The keys of JARVIS are nobody else's business.
    around = {name: value for name, value in os.environ.items() if name not in keys.VARIABLES}
    around |= {"PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1", "GIT_TERMINAL_PROMPT": "0", "NO_COLOR": "1"}
    how: dict[str, Any] = {
        "cwd": folder,
        "env": around,
        "stdin": asyncio.subprocess.DEVNULL,
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.STDOUT,
        "creationflags": windows.HIDDEN,
    }
    try:
        if isinstance(command, str):
            process = await asyncio.create_subprocess_shell(command, **how)
        else:
            process = await asyncio.create_subprocess_exec(*command, **how)
    except OSError as error:
        name = command if isinstance(command, str) else command[0]
        raise CannotDo(f"「{name}」を起動できません（{error.strerror}）。入っていないようです。") from error
    if sys.platform == "win32":
        with suppress(OSError):
            winjob.tie(process.pid)
    assert process.stdout
    said = bytearray()
    try:
        async with asyncio.timeout(limit):
            while block := await process.stdout.read(65536):
                said += block
                # The end is what tells how it went.
                del said[: max(0, len(said) - 200_000)]
            return await process.wait(), documents.decoded(bytes(said))
    except TimeoutError:
        return None, documents.decoded(bytes(said))
    finally:
        _end(process.pid)


def _end(pid: int) -> None:
    """Ends it with all that it has started, if it is still there."""
    try:
        first = psutil.Process(pid)
        everybody = [*first.children(recursive=True), first]
    except psutil.NoSuchProcess:
        return
    for process in everybody:
        with suppress(psutil.NoSuchProcess):
            process.kill()


def _is_utf8(raw: bytes) -> bool:
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _text(about: str) -> dict[str, str]:
    return {"type": "string", "description": about}
