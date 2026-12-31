"""Takes things out of the recycle bin again.

For each thing in there Windows keeps two files: $R… is the thing itself, and
$I… says where it was and when it was thrown away.
"""

import os
from collections.abc import Iterator
from pathlib import Path

from ..core.hands import CannotDo


def put_back(path: Path) -> None:
    """Puts what was thrown away last from this place back there."""
    if path.exists():
        raise CannotDo(f"「{path.name}」と同じ名前のものが、もう元の場所にあります。")
    wanted = str(path).lower()
    found = [(at, about) for about, was, at in _thrown_away(path) if was.lower() == wanted]
    if not found:
        raise CannotDo(f"「{path.name}」は、ごみ箱にもうありません。")
    about = max(found)[1]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        os.rename(about.with_name(f"$R{about.name[2:]}"), path)
        about.unlink()
    except OSError as error:
        raise CannotDo(f"「{path.name}」を元に戻せませんでした（{error.strerror}）。") from error


def _thrown_away(path: Path) -> Iterator[tuple[Path, str, int]]:
    """What is said about each thing in the bin of the same drive, where it was, and when it went."""
    # Everybody has a folder of their own in there, and Windows shows us only what is in ours.
    for about in Path(path.anchor, "$Recycle.Bin").glob("*/$I*"):
        try:
            told = about.read_bytes()
        except OSError:
            continue
        # Windows 10 and later write how long the name is in front of it.
        begins = 28 if told[:1] == b"\2" else 24
        was = told[begins:].decode("utf-16-le", "replace").partition("\0")[0]
        yield about, was, int.from_bytes(told[16:24], "little")
