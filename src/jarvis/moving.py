"""Takes along what has been fetched already when the user wants the big files in another folder."""

import json
import logging
import os
import shutil
from collections.abc import Iterable, Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from .config import Folders
from .downloads import SPEECH_MODELS
from .services import ENGINE
from .tell import OnProgress

log = logging.getLogger(__name__)

_PIECE = 16 * 1024 * 1024


@dataclass(frozen=True)
class Item:
    """A file, or a folder whose files are only of use together."""

    source: Path
    target: Path
    size: int
    # Whether somebody else needs it where it is.
    shared: bool = False
    # Whether it has arrived already. Then all that is left to do is to clear away the old one.
    there: bool = False


def items(old: Folders, new: Folders, models: Iterable[str]) -> list[Item]:
    """What is in the old folders and belongs into the new ones; nothing if all of it is there.

    What makes a set of files complete comes last: should this break off, the
    setup sees that something is missing, and goes on.
    """
    found: list[Item] = []
    if old.speech != new.speech:
        for model in SPEECH_MODELS:
            if model.present(old.speech):
                there = model.present(new.speech)
                found.append(Item(old.speech / model.name, new.speech / model.name, model.size, there=there))
    if old.voicevox != new.voicevox and (old.voicevox / ENGINE).is_file():
        there = (new.voicevox / ENGINE).is_file()
        size = 0 if there else sum(file.stat().st_size for file in _files(old.voicevox))
        found.append(Item(old.voicevox, new.voicevox, size, there=there))
    if (source := old.usual_models) != (target := new.usual_models):
        found += _models(source, target, models)
    return found if size_of(found) else []


def size_of(items: Iterable[Item]) -> int:
    """How much there is to carry."""
    return sum(item.size for item in items if not item.there)


def carry(items: list[Item], *, tidy: bool, on_progress: OnProgress) -> None:
    """Puts them into the new folders. `tidy`: and takes them out of the old ones.

    That comes at the very end, so until then the old ones can still be used.
    """
    size, done = size_of(items), 0
    for item in items:
        if item.there:
            continue
        item.target.parent.mkdir(parents=True, exist_ok=True)
        if tidy and not item.shared and _moved(item):
            done += item.size
            on_progress(done, size)
            continue
        for source in _files(item.source):
            for piece in _copied(source, item.target / source.relative_to(item.source)):
                done += piece
                on_progress(done, size)
    if tidy:
        for item in items:
            if not item.shared:
                # What has another name by now may have left an empty folder.
                for file in _files(item.source) or [item.source]:
                    _remove(file)


def _files(thing: Path) -> list[Path]:
    """All that belongs to it. In the folder of the engine, the program comes last."""
    if not thing.is_dir():
        return [thing] if thing.exists() else []
    return sorted(
        (file for file in thing.rglob("*") if file.is_file()), key=lambda file: file == thing / ENGINE
    )


def _moved(item: Item) -> bool:
    """Whether it was enough to give it another name. That is only possible on the same drive."""
    try:
        os.rename(item.source, item.target)
    except OSError:
        return False
    return True


def _copied(source: Path, target: Path) -> Iterator[int]:
    """Copies a file, and tells how much of it was added. It only gets its name when it is complete."""
    target.parent.mkdir(parents=True, exist_ok=True)
    unfinished = target.with_name(f"{target.name}.part")
    with source.open("rb") as content, unfinished.open("wb") as copy:
        while piece := content.read(_PIECE):
            copy.write(piece)
            yield len(piece)
    shutil.copystat(source, unfinished)
    unfinished.replace(target)


def _remove(file: Path) -> None:
    try:
        file.unlink(missing_ok=True)
    except OSError as error:
        # An Ollama that is running may hold on to it.
        log.warning("%s stays: %s", file, error)
        return
    # Folders that are empty now go too, up to the first one that is not.
    with suppress(OSError):
        for folder in file.parents:
            folder.rmdir()


def has_models(folders: Folders, names: Iterable[str]) -> bool:
    """Whether Ollama has all of these there."""
    return all((folders.usual_models / _list_of(name)).is_file() for name in names)


def _models(old: Path, new: Path, names: Iterable[str]) -> list[Item]:
    """The files of these models of Ollama: a list for each model, and the blobs that are in it."""
    lists = {file.relative_to(old): _blobs(file) for file in (old / "manifests").rglob("*") if file.is_file()}
    # A list that can't be read may be of a model that needs any of them.
    unclear = None in lists.values()
    ours = {
        part: blobs
        for part in map(_list_of, names)
        if (blobs := lists.pop(part, None))
        and all(any((place / "blobs" / blob).is_file() for place in (old, new)) for blob in blobs)
    }
    others = {blob for blobs in lists.values() for blob in blobs or ()}
    needed = dict.fromkeys(blob for blobs in ours.values() for blob in blobs)
    parts = [(Path("blobs", blob), unclear or blob in others) for blob in needed]
    parts += [(part, False) for part in ours]
    return [
        Item(old / part, new / part, (old / part).stat().st_size, shared, there=(new / part).is_file())
        for part, shared in parts
        if (old / part).is_file()
    ]


def _list_of(name: str) -> Path:
    """Where Ollama keeps the list of a model's files: "gemma4:12b" is short for a longer name."""
    *place, last = name.split("/")
    model, _, tag = last.partition(":")
    usual = ("registry.ollama.ai", "library")[: max(0, 2 - len(place))]
    return Path("manifests", *usual, *place, model, tag or "latest")


def _blobs(file: Path) -> list[str] | None:
    """The files that a list names; None if it can't be read."""
    try:
        manifest = json.loads(file.read_text(encoding="utf-8"))
        parts = [manifest["config"], *manifest["layers"]]
        return [str(part["digest"]).replace(":", "-") for part in parts]
    except (OSError, ValueError, KeyError, TypeError):
        log.warning("%s can't be read", file)
        return None
