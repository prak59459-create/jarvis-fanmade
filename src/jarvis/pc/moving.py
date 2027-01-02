"""Moves, copies and writes files so that it can be taken back."""

import asyncio
import shutil
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

from ..core.hands import CannotDo
from . import documents

# From where, and where to
Pair = tuple[Path, Path]


def move(pairs: Sequence[Pair]) -> list[Path]:
    """Moves them one by one. If one can't be moved, all are back where they were. Returns the new folders."""
    made: list[Path] = []
    moved: list[Pair] = []
    try:
        for old, new in pairs:
            missing = [folder for folder in (new.parent, *new.parent.parents) if not folder.exists()]
            for folder in reversed(missing):
                folder.mkdir()
                made.append(folder)
            shutil.move(old, new)
            moved.append((old, new))
    except OSError:
        move_back(moved, made)
        raise
    return made


def move_back(pairs: Sequence[Pair], made: Iterable[Path]) -> None:
    """The way back. The folders that were made for it go as well, unless something else is in there by now."""
    for old, new in reversed(pairs):
        if old.exists():
            raise CannotDo(f"元の場所に、もう別の「{old.name}」があります。")
        shutil.move(new, old)
    for folder in reversed(list(made)):
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def copy(pairs: Sequence[Pair]) -> None:
    for old, new in pairs:
        new.parent.mkdir(parents=True, exist_ok=True)
        if old.is_dir():
            shutil.copytree(old, new)
        else:
            shutil.copy2(old, new)


def write(file: Path, text: str, *, append: bool) -> bytes | None:
    """Writes it as the usual programs like to read it. Returns what was there before."""
    before = file.read_bytes() if file.exists() else None
    whole = text.replace("\r\n", "\n")
    whole = whole if whole.endswith("\n") else f"{whole}\n"
    kind = file.suffix.lower()
    # Excel takes Japanese for something else unless this file begins with a mark.
    code, line = "utf-8-sig" if kind == ".csv" else "utf-8", "\r\n" if kind in (".txt", ".csv") else "\n"
    if append and before:
        # It goes on as it has begun: whoever reads this file may know only that way.
        there = documents.decoded(before)
        code, line = documents.code_of(before), "\r\n" if "\r\n" in there else "\n"
        whole = f"{there.replace('\r\n', '\n').rstrip('\n')}\n{whole}"
    file.parent.mkdir(parents=True, exist_ok=True)
    try:
        raw = whole.replace("\n", line).encode(code)
    except UnicodeEncodeError:
        # The old Japanese way has no letters for 「☕」.
        raw = whole.replace("\n", line).encode("utf-8-sig")
    file.write_bytes(raw)
    return before


async def in_thread[T](do: Callable[[], T]) -> T:
    """Does it beside everything else. What the disk does not like is said in words."""
    try:
        return await asyncio.to_thread(do)
    except PermissionError as error:
        raise CannotDo("ほかのアプリが使っているか、書き込めない場所です。") from error
    except OSError as error:
        raise CannotDo(f"ファイルを扱えませんでした（{error.strerror or error}）。") from error
