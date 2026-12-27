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
    source: Path
    target: Path
    size: int
    # Whether somebody else needs it where it is.
    shared: bool = False


def items(old: Folders, new: Folders, models: Iterable[str]) -> list[Item]:
    """Everything that is in the old folders and not in the new ones.

    What makes a set of files complete comes last: should this break off, the
    setup sees that something is missing, and fetches it.
    """
    found: list[Item] = []
    if old.speech != new.speech:
        for model in SPEECH_MODELS:
            if model.present(old.speech) and not model.present(new.speech):
                found.append(Item(old.speech / model.name, new.speech / model.name, model.size))
    program = old.voicevox / ENGINE
    if old.voicevox != new.voicevox and program.is_file() and not (new.voicevox / ENGINE).is_file():
        parts = [file for file in old.voicevox.rglob("*") if file.is_file() and file != program]
        for file in [*parts, program]:
            target = new.voicevox / file.relative_to(old.voicevox)
            found.append(Item(file, target, file.stat().st_size))
    if (source := old.usual_models) != (target := new.usual_models):
        found += _models(source, target, models)
    return found


def carry(items: list[Item], *, tidy: bool, on_progress: OnProgress) -> None:
    """Puts them into the new folders. `tidy`: and takes them out of the old ones."""
    size, done = sum(item.size for item in items), 0
    for item in items:
        item.target.parent.mkdir(parents=True, exist_ok=True)
        if not (tidy and not item.shared and _moved(item)):
            unfinished = item.target.with_name(f"{item.target.name}.part")
            for piece in _copied(item.source, unfinished):
                on_progress(done + piece, size)
            unfinished.replace(item.target)
        done += item.size
        on_progress(done, size)
    if tidy:
        for item in items:
            if not item.shared:
                _remove(item.source)


def _moved(item: Item) -> bool:
    """Whether it was enough to give it another name. That is only possible on the same drive."""
    try:
        os.rename(item.source, item.target)
    except OSError:
        return False
    return True


def _copied(source: Path, target: Path) -> Iterator[int]:
    """Copies a file, and tells how far it is."""
    done = 0
    with source.open("rb") as content, target.open("wb") as copy:
        while piece := content.read(_PIECE):
            copy.write(piece)
            done += len(piece)
            yield done
    shutil.copystat(source, target)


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


def _models(old: Path, new: Path, names: Iterable[str]) -> list[Item]:
    """The files of these models of Ollama: a list for each model, and the blobs that are in it."""
    lists = {file.relative_to(old): _blobs(file) for file in (old / "manifests").rglob("*") if file.is_file()}
    # A list that can't be read may be of a model that needs any of them.
    unclear = None in lists.values()
    ours = {
        part: blobs
        for part in map(_list_of, names)
        if (blobs := lists.pop(part, None))
        and not (new / part).is_file()
        and all((old / "blobs" / blob).is_file() for blob in blobs)
    }
    others = {blob for blobs in lists.values() for blob in blobs or ()}
    items = [
        Item(source, new / "blobs" / blob, source.stat().st_size, unclear or blob in others)
        for blob in dict.fromkeys(blob for blobs in ours.values() for blob in blobs)
        if not (new / "blobs" / blob).is_file() and (source := old / "blobs" / blob)
    ]
    return items + [Item(old / part, new / part, (old / part).stat().st_size) for part in ours]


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
