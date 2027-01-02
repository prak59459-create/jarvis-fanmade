"""Puts files in the place of others so that nothing gets lost by it, not even if the power is cut meanwhile."""

import os
import time
from contextlib import suppress
from pathlib import Path

# An editor or a virus scanner may have the file open just now, and Windows does not replace it then.
_TRIES, _PAUSE = 10, 0.1


def write(file: Path, content: str | bytes) -> None:
    """Writes it anew. There is always either all of the old or all of the new content."""
    unfinished = file.with_name(f"{file.name}.part")
    with unfinished.open("wb") as target:
        target.write(content.encode() if isinstance(content, str) else content)
    put(unfinished, file)


def put_aside(file: Path) -> Path:
    """Makes room for another one. Whoever knows more about it may still get something out of it."""
    aside = file.with_name(f"{file.name}.broken-{time.strftime('%Y%m%d-%H%M%S')}")
    file.replace(aside)
    return aside


def put(unfinished: Path, file: Path) -> None:
    """Puts a file that was written beside it in the place of another."""
    with unfinished.open("rb+") as written:
        # Otherwise its name may reach the disk before what is in it.
        os.fsync(written.fileno())
    for left in reversed(range(_TRIES)):
        try:
            unfinished.replace(file)
            return
        except PermissionError:
            if not left:
                raise
            time.sleep(_PAUSE)


class Table:
    """A file to which lines are added for years. Now and then the oldest ones go."""

    def __init__(self, file: Path, head: str, most: int, kept: int) -> None:
        self._file, self._head = file, head
        self._most, self._kept = most, kept

    def add(self, *lines: str) -> None:
        self._file.parent.mkdir(parents=True, exist_ok=True)
        with self._file.open("a", encoding="utf-8") as table:
            if not table.tell():
                table.write(f"{self._head}\n")
            table.writelines(f"{line}\n" for line in lines)

    def make_room(self) -> None:
        with suppress(OSError):
            lines = self.lines()
            if len(lines) > self._most:
                write(self._file, "\n".join([self._head, *lines[-self._kept :], ""]))

    def lines(self) -> list[str]:
        try:
            return self._file.read_text("utf-8", errors="replace").splitlines()
        except OSError:
            return []
