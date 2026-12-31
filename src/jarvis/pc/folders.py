"""The folders in which JARVIS may read and write, and what people call what is in them.

Whatever is said to be a file passes `Allowed.find`. It follows every link
first, so nothing leads out of these folders.
"""

import os
import re
import stat
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..core.hands import CannotDo
from ..core.text import fold
from . import windows

# The permissions for what is done to files, see [allow] in config.toml
FILES = "files"
DELETE = "delete"
COMMANDS = "commands"

# The folders that everybody has, by what Windows and people call them; the first is how JARVIS calls it.
KNOWN = {
    "desktop": ("デスクトップ",),
    "documents": ("ドキュメント", "書類", "マイドキュメント"),
    "downloads": ("ダウンロード",),
    "pictures": ("ピクチャ", "ピクチャー", "写真", "画像"),
    "music": ("ミュージック", "音楽"),
    "videos": ("ビデオ", "動画"),
}
# Nobody looks for anything in there.
_FULL_OF_PARTS = {
    "node_modules",
    "__pycache__",
    "site-packages",
    "venv",
    "$recycle.bin",
    "system volume information",
    "appdata",
}
# With these somebody else could get in.
_SECRET = re.compile(r"^(\.env(\..+)?|id_(rsa|dsa|ecdsa|ed25519)|.+\.(pem|key|pfx|p12|kdbx|ppk|gpg))$", re.I)
# Windows takes these for a printer or a keyboard, whatever comes behind them.
_DEVICE = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d|conin\$|conout\$)\s*(\..*)?$", re.I)
_NOT_IN_NAMES = re.compile(r'[<>:"|?*\x00-\x1f]')
_HIDDEN = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
# So long nobody looks again whether the folders are there.
_FRESH = 5.0


@dataclass(frozen=True)
class Item:
    """A file or a folder as somebody sees it in a list."""

    path: Path
    is_folder: bool
    size: int
    # When it was changed last, in seconds since 1970
    at: float


class Allowed:
    """The folders that the user has let JARVIS into."""

    def __init__(self, chosen: Callable[[], Sequence[str]], own: Path) -> None:
        self._chosen = chosen
        # The folder of JARVIS itself, with its settings and its memory
        self._own = real(own)
        self._found: tuple[tuple[str, ...], float, dict[str, Path]] = ((), 0.0, {})

    @property
    def all(self) -> dict[str, Path]:
        """By the names that JARVIS has for them, as they really are."""
        chosen, (before, until, found) = tuple(self._chosen()), self._found
        if chosen != before or time.monotonic() > until:
            found = self._look(chosen)
            self._found = chosen, time.monotonic() + _FRESH, found
        return found

    def _look(self, chosen: Sequence[str]) -> dict[str, Path]:
        found: dict[str, Path] = {}
        for one in chosen:
            name, path = KNOWN[one][0] if one in KNOWN else Path(one).name or one, _path_of(one)
            if path and path.is_dir():
                found[name if name not in found else str(path)] = real(path)
        return found

    def named(self, said: str) -> tuple[str, Path] | None:
        """One of them by what people call it: 「ダウンロードフォルダ」"""
        word = fold(re.sub(r"の?(?:フォルダー?|ディレクトリ)$", "", said.strip()))
        names = {fold(name): one[0] for one in KNOWN.values() for name in one} | {
            name: one[0] for name, one in KNOWN.items()
        }
        for name, path in self.all.items():
            if word in (fold(name), fold(str(path))) or names.get(word) == name:
                return name, path
        return None

    def find(self, said: str, *, new: bool = False) -> Path:
        """What is meant by 「ダウンロード/請求書.pdf」, or by a whole path. Raises CannotDo if that is none of ours.

        `new`: it does not have to be there yet.
        """
        path = self._meant(said.strip().strip("「」『』\"'"))
        if not self.reaches(path):
            raise CannotDo(
                f"「{said}」は、使ってよいフォルダの外にあります。使えるのは {'、'.join(self.all)} の中だけです。"
            )
        if new:
            for name in path.parts[1:]:
                if _NOT_IN_NAMES.search(name) or _DEVICE.match(name) or name != name.rstrip(". "):
                    raise CannotDo(f"「{name}」は、ファイルやフォルダの名前にできません。")
        elif not path.exists():
            raise CannotDo(f"「{self.short(path)}」はありません。")
        return path

    def _meant(self, said: str) -> Path:
        first, _, rest = said.replace("\\", "/").partition("/")
        if first and (base := self.named(first)):
            return real(base[1] / rest)
        if Path(said).is_absolute():
            return real(Path(said))
        if not said or not self.all:
            raise CannotDo("ファイルの場所が分かりません。")
        # Somebody left out where it is. That is no matter if there is only one of this name.
        found = [item.path for item in self.walk(limit=3) if fold(item.path.name) == fold(said)]
        if len(found) == 1:
            return found[0]
        if found:
            raise CannotDo(f"「{said}」はいくつもあります: {'、'.join(map(self.short, found[:10]))}")
        raise CannotDo(f"「{said}」は見つかりません。「ダウンロード/名前」のように、場所から書いてください。")

    def reaches(self, path: Path) -> bool:
        """Whether JARVIS may touch what really is there, with every link followed."""
        inside = any(path == base or base in path.parents for base in self.all.values())
        mine = path == self._own or self._own in path.parents
        # A colon behind the drive leads into something that no list of files shows.
        return inside and not mine and ":" not in str(path)[2:]

    def short(self, path: Path) -> str:
        """「ダウンロード/請求書.pdf」"""
        for name, base in self.all.items():
            if path == base:
                return name
            if base in path.parents:
                return f"{name}/{path.relative_to(base).as_posix()}"
        return str(path)

    def is_base(self, path: Path) -> bool:
        return path in self.all.values()

    def walk(self, *bases: Path, limit: float = 6.0) -> Iterator[Item]:
        """All that is in these folders, or in all of them, what is near the top first. It stops after `limit` seconds."""
        end = time.monotonic() + limit
        left = deque(bases or self.all.values())
        seen = set(left)
        while left and time.monotonic() < end:
            for item in entries(left.popleft()):
                if item.path == self._own:
                    continue
                if item.is_folder and item.path not in seen and item.path.name.lower() not in _FULL_OF_PARTS:
                    seen.add(item.path)
                    left.append(item.path)
                yield item


def entries(folder: Path) -> list[Item]:
    """What somebody sees who opens it. Links lead elsewhere, so they are not shown."""
    found = []
    try:
        with os.scandir(folder) as there:
            for entry in there:
                try:
                    about = entry.stat(follow_symlinks=False)
                    hidden = getattr(about, "st_file_attributes", 0) & _HIDDEN
                    if hidden or entry.name.startswith(".") or entry.is_symlink() or entry.is_junction():
                        continue
                    found.append(Item(Path(entry.path), entry.is_dir(), about.st_size, about.st_mtime))
                except OSError:
                    continue
    except OSError:
        return []
    return found


def real(path: Path) -> Path:
    """Where it is when every link on the way has been followed."""
    return Path(os.path.realpath(path).removeprefix("\\\\?\\"))


def is_secret(path: Path) -> bool:
    """Whether it holds a key or passwords, which are nobody's business."""
    return bool(_SECRET.match(path.name))


def free(path: Path, taken: Iterable[Path] = ()) -> Path:
    """The same name, or 「名前 (2)」 and so on if there is one already."""
    taken = set(taken)
    number, tried = 1, path
    while tried.exists() or tried in taken:
        number += 1
        tried = path.with_name(f"{path.stem} ({number}){path.suffix}")
    return tried


def _path_of(one: str) -> Path | None:
    return windows.folder(one) if one in KNOWN else Path(one)
