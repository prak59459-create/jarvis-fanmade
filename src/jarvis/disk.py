"""Puts files in the place of others so that nothing gets lost by it, not even if the power is cut meanwhile."""

import os
import time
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
