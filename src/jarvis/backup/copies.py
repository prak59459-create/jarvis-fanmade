"""Copies of what nobody could bring back: what JARVIS keeps in mind, the rules, the record and the settings.

Each is one ZIP file in data/backup. What stands in the user's own documents is
not in it, because that can be read again. Neither are the keys: only Windows
has them.
"""

import json
import logging
import platform
import re
import shutil
import sqlite3
import time
import zipfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import config as settings
from .. import disk, store
from ..config import Config, ConfigError
from ..memory.library import Sort
from ..store import Broken, Store, open_store

log = logging.getLogger(__name__)

_NAME, _STAMP = re.compile(r"jarvis-(\d{4}-\d\d-\d\d-\d{6})\.zip"), "%Y-%m-%d-%H%M%S"
_UNFINISHED = "unfinished-"
_MEMORY, _CONFIG, _TOOLS, _ABOUT = "jarvis.db", "config.toml", "mcp.json", "about.json"
# When JARVIS was last made to forget everything. No copy from before that may stay.
_FORGOT = "forgot"
# Which ones stay: the last few in any case, and the last one of each of so many days and of so many weeks
_LAST, _DAYS, _WEEKS = 3, 7, 4
_LONGEST = timedelta(days=35)
# None gets nearly as big. Somebody may have put anything into a ZIP file.
_BIGGEST = 4_000_000_000
# Another program may have the database open for a moment.
_TRIES, _PAUSE = 3, 1.0


class NoCopy(Exception):
    """It can't be made or can't be used; the message says why, for the user."""


@dataclass(frozen=True)
class Copy:
    file: Path
    made: datetime
    # How much the user will find in it
    notes: int
    rules: int
    computer: str
    size: int
    holds: frozenset[str]

    @property
    def called(self) -> str:
        return f"{self.made.month}月{self.made.day}日 {self.made.hour}:{self.made.minute:02}"

    @property
    def has_memory(self) -> bool:
        return _MEMORY in self.holds

    @property
    def has_setup(self) -> bool:
        return _CONFIG in self.holds or _TOOLS in self.holds

    @property
    def is_from_here(self) -> bool:
        """Whether it was made on this computer."""
        return self.computer == platform.node()


def folder() -> Path:
    return settings.home() / "data" / "backup"


def there_are(place: Path | None = None) -> list[Copy]:
    """All of them, the newest first."""
    found = []
    for _, file in _named(place or folder()):
        try:
            found.append(look_into(file))
        except NoCopy as why:
            log.warning("%s", why)
    return found


def latest(place: Path | None = None) -> datetime | None:
    """When the newest was made."""
    return next((at for at, _ in _named(place or folder())), None)


def look_into(file: Path) -> Copy:
    """What a file holds. Raises NoCopy if it is none of these copies."""
    try:
        with zipfile.ZipFile(file) as archive:
            if archive.getinfo(_ABOUT).file_size > 10_000:
                raise ValueError("about.json is too long")
            about = json.loads(archive.read(_ABOUT))
            return Copy(
                *(file, datetime.fromisoformat(about["made"]), int(about["notes"]), int(about["rules"])),
                *(str(about["computer"]), file.stat().st_size, frozenset(archive.namelist())),
            )
    except (OSError, LookupError, ValueError, TypeError, zipfile.BadZipFile) as error:
        raise NoCopy(f"{file.name} は JARVIS の控えではないか、壊れています。") from error


def make() -> Copy:
    """Makes one of how everything is now, whether JARVIS is running or not. Raises NoCopy."""
    now = datetime.now()
    while (file := folder() / f"jarvis-{now:{_STAMP}}.zip").exists():
        now += timedelta(seconds=1)
    with _workplace() as work:
        counts = {"notes": 0, "rules": 0}
        unfinished = work / "copy.zip"
        with zipfile.ZipFile(unfinished, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as archive:
            database = settings.home() / "data" / _MEMORY
            if database.exists():
                counts = _write_lean(database, work / _MEMORY)
                archive.write(work / _MEMORY, _MEMORY)
            for name in (_CONFIG, _TOOLS):
                if (settings.home() / name).exists():
                    archive.write(settings.home() / name, name)
            about = {"made": now.isoformat(timespec="seconds"), "computer": platform.node(), **counts}
            archive.writestr(_ABOUT, json.dumps(about, ensure_ascii=False))
        disk.put(unfinished, file)
    _tidy(folder())
    log.info("copied: %s", file.name)
    return look_into(file)


def put_also(place: Path) -> None:
    """Puts the newest into another folder, too, unless it is there already. Raises NoCopy."""
    file = next((file for _, file in _named(folder())), None)
    if not file:
        return
    target = place / file.name
    try:
        if not target.exists():
            place.mkdir(exist_ok=True)
            unfinished = target.with_suffix(".part")
            shutil.copyfile(file, unfinished)
            disk.put(unfinished, target)
    except OSError as error:
        raise NoCopy(f"{place} に控えを置けません: {error}") from error
    _tidy(place)


def begin_also(place: Path) -> None:
    """From now on they are to be in another folder, too: there is one from the first moment on. Raises NoCopy."""
    if place == folder() or folder() in place.parents:
        raise NoCopy("そこは、いつもの置き場所です。ほかのドライブなどを選んでください。")
    if not latest():
        make()
    put_also(place)


def write_out(file: Path) -> Path:
    """Makes one wherever the user wants to have it, to take it to another computer. Raises NoCopy."""
    if file.is_dir():
        file /= f"JARVIS {datetime.now():%Y-%m-%d}.zip"
    elif file.suffix.lower() != ".zip":
        file = file.with_name(f"{file.name}.zip")
    made = make()
    try:
        shutil.copyfile(made.file, file)
    except OSError as error:
        raise NoCopy(f"{file} に書き出せません: {error}") from error
    return file


def drop(copies: Sequence[Copy], also: Path | None) -> None:
    """Raises NoCopy if one of them stays."""
    for copy in copies:
        for place in (folder(), *([also] if also else [])):
            try:
                (place / copy.file.name).unlink(missing_ok=True)
            except OSError as error:
                raise NoCopy(f"{copy.called} の控えを消せません: {error}") from error


def forget() -> None:
    """Something was forgotten for good, so no copy may hold it any more. Raises NoCopy."""
    try:
        folder().mkdir(parents=True, exist_ok=True)
        # The other place may be out of reach just now. Those that are there go as soon as it is back.
        disk.write(folder() / _FORGOT, datetime.now().isoformat(timespec="seconds"))
        for _, file in _named(folder()):
            file.unlink(missing_ok=True)
    except OSError as error:
        raise NoCopy(f"控えを消せません: {error}") from error


def start_over(also: Path | None) -> None:
    """The same, and there is a new one afterwards. Raises NoCopy."""
    forget()
    for _, file in _named(also) if also else ():
        with suppress(OSError):
            file.unlink()
    make()
    if also:
        put_also(also)


def how_big(size: int) -> str:
    return f"{size / 1e6:.1f} MB" if size >= 100_000 else f"{max(1, size // 1000)} KB"


# The way back


def take_back(copy: Copy, *, memory: bool, setup: bool) -> None:
    """Makes everything as it was then. JARVIS must not be running.

    `memory`: what it keeps in mind, the rules and the record. `setup`: the settings, and the tools that were added.
    Raises NoCopy; then everything is as it was before.
    """
    wanted = ((_MEMORY, memory), (_CONFIG, setup), (_TOOLS, setup))
    with _workplace() as work:
        _unpack(copy, work, [name for name, wants in wanted if wants])
        if memory:
            _check(work / _MEMORY)
        if setup:
            _make_fit(work, copy)
        try:
            # So that even this can be taken back
            make()
        except NoCopy as why:
            log.warning("what there is now is put aside: %s", why)
            _put_aside([name for name, wants in wanted if wants])
        if memory:
            _put_memory(work / _MEMORY)
        for name in (_CONFIG, _TOOLS) if setup else ():
            if (work / name).exists():
                disk.put(work / name, settings.home() / name)
            else:
                (settings.home() / name).unlink(missing_ok=True)
    log.info("everything is as it was in %s", copy.file.name)


def open_memory() -> tuple[Store, str]:
    """Opens the database. If it is damaged, the newest good copy takes its place.

    What the user has to know about that comes along. It is empty if all is well.
    """
    file = settings.home() / "data" / _MEMORY
    lost = not file.exists() and latest() is not None
    for left in reversed(range(_TRIES)):
        try:
            if _is_from_before(file):
                # In case the user wants to go back to the JARVIS that made it
                with suppress(NoCopy):
                    make()
            return open_store(file), _LOST if lost else ""
        except Broken as error:
            log.error("the database is damaged: %s", error)
            break
        except (sqlite3.Error, OSError) as error:
            log.error("the database can't be opened: %r", error)
            if not left:
                # Better a JARVIS without a memory than none at all. Nothing that is there gets lost.
                why = store.trouble(error) if isinstance(error, sqlite3.Error) else str(error)
                return open_store(None), f"今回は、何も覚えておけません。{why}"
            time.sleep(_PAUSE)
    aside = store.put_aside(file)
    for copy in there_are():
        try:
            with _workplace() as work:
                _unpack(copy, work, [_MEMORY])
                _check(work / _MEMORY)
                _put_memory(work / _MEMORY)
            return open_store(file), (
                f"記憶のファイルが壊れていたので、{copy.called} の控えに戻しました。"
                "そのあとに覚えたことや予約は、残っていません。"
            )
        except (NoCopy, Broken, sqlite3.Error) as error:
            log.error("%s can't be used either: %r", copy.file.name, error)
    return open_store(file), (
        f"記憶のファイルが壊れていて、使える控えもないので、空から始めます。壊れたファイルは data の {aside.name} です。"
    )


_LOST = "記憶のファイルが見つからないので、空から始めます。前の状態に戻すには、「控えと引っ越し」で控えを選んでください。"


# The settings alone


def keep_settings() -> None:
    """JARVIS can read them, so they can take the place of others that it can't read one day."""
    there, kept = settings.home() / _CONFIG, folder() / _CONFIG
    try:
        content = there.read_bytes()
        if not kept.exists() or kept.read_bytes() != content:
            kept.parent.mkdir(parents=True, exist_ok=True)
            disk.write(kept, content)
    except OSError as error:
        log.warning("the settings were not kept: %s", error)


def former_settings() -> datetime | None:
    """Since when the settings were as they were the last time that JARVIS could read them."""
    try:
        settings.load(folder() / _CONFIG)
        return datetime.fromtimestamp((folder() / _CONFIG).stat().st_mtime)
    except (ConfigError, OSError):
        return None


def settings_back() -> None:
    """Puts these in the place of config.toml, and that one aside. Raises OSError."""
    there, content = settings.home() / _CONFIG, (folder() / _CONFIG).read_bytes()
    if there.exists():
        disk.put_aside(there)
    disk.write(there, content)


# The parts of the work


def _named(place: Path) -> list[tuple[datetime, Path]]:
    """The files in a folder that are called like copies, the newest first."""
    try:
        files = [(found[1], file) for file in place.iterdir() if (found := _NAME.fullmatch(file.name))]
    except OSError:
        return []
    return sorted(((datetime.strptime(at, _STAMP), file) for at, file in files), reverse=True)


@contextmanager
def _workplace() -> Iterator[Path]:
    """A folder for what is not finished, on the same disk."""
    try:
        folder().mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=folder(), prefix=_UNFINISHED) as work:
            yield Path(work)
    except Broken as error:
        raise NoCopy(store.DAMAGED) from error
    except sqlite3.Error as error:
        raise NoCopy(store.trouble(error)) from error
    except (OSError, zipfile.BadZipFile) as error:
        raise NoCopy(f"控えを扱えません: {error}") from error


def _write_lean(source: Path, target: Path) -> dict[str, int]:
    """Out of the database only what nobody could bring back. Returns how much of it there is."""
    with closing(sqlite3.connect(source)) as there, closing(sqlite3.connect(target)) as copy:
        # A damaged one must not push out the good ones.
        store.check(there)
        there.backup(copy)
        copy.execute("PRAGMA journal_mode = DELETE")
        copy.execute("PRAGMA foreign_keys = ON")
        if copy.execute("PRAGMA user_version").fetchone()[0] < store.WITH_MEMORY:
            return {"notes": 0, "rules": 0}
        with copy:
            copy.execute("DELETE FROM documents WHERE kind = ?", (Sort.FILE,))
            # What the texts mean is worked out again.
            copy.execute("UPDATE passages SET vector = NULL")
            copy.execute("UPDATE notes SET vector = NULL")
        copy.execute("VACUUM")
        return {
            what: int(copy.execute(f"SELECT count(*) FROM {what}").fetchone()[0])
            for what in ("notes", "rules")
        }


def _unpack(copy: Copy, work: Path, names: Sequence[str]) -> None:
    with zipfile.ZipFile(copy.file) as archive:
        for name in names:
            if name in copy.holds:
                if archive.getinfo(name).file_size > _BIGGEST:
                    raise NoCopy(f"{copy.file.name} は大きすぎます。")
                archive.extract(name, work)
    if _MEMORY in names and not copy.has_memory:
        raise NoCopy("この控えには、記憶が入っていません。")


def _check(file: Path) -> None:
    """Whether JARVIS can go on with this database."""
    try:
        with closing(sqlite3.connect(file)) as there:
            store.check(there)
            (version,) = there.execute("PRAGMA user_version").fetchone()
            there.execute("SELECT count(*) FROM deeds").fetchone()
    except (sqlite3.Error, Broken) as error:
        raise NoCopy("この控えは壊れています。ほかの控えを選んでください。") from error
    if version > store.VERSION:
        raise NoCopy("もっと新しい JARVIS で作った控えです。先に JARVIS を更新してください。")


def _is_from_before(file: Path) -> bool:
    """Whether an older JARVIS made it, so that it will be changed now."""
    if not file.exists():
        return False
    try:
        with closing(sqlite3.connect(file)) as there:
            return 0 < int(there.execute("PRAGMA user_version").fetchone()[0]) < store.VERSION
    except sqlite3.Error:
        # That comes out as soon as it is opened.
        return False


def _put_memory(file: Path) -> None:
    there = settings.home() / "data" / _MEMORY
    for part in store.PARTS:
        # They belong to the one that goes.
        there.with_name(there.name + part).unlink(missing_ok=True)
    disk.put(file, there)


def _put_aside(names: Sequence[str]) -> None:
    for name in names:
        file = settings.home() / ("data" if name == _MEMORY else "") / name
        if file.exists():
            (store if name == _MEMORY else disk).put_aside(file)


def _make_fit(work: Path, copy: Copy) -> None:
    """Leaves out of the settings what only went for another computer, and what nobody here has agreed to."""
    if (file := work / _CONFIG).exists():
        try:
            before = settings.load(file)
            if not copy.is_from_here:
                settings.change(_of_that_computer(before), file)
        except ConfigError as error:
            raise NoCopy(f"この控えの設定は使えません。{error}") from error
    if (file := work / _TOOLS).exists() and copy.file.parent != folder():
        try:
            content = json.loads(file.read_text(encoding="utf-8-sig"))
            for about in content["mcpServers"].values():
                # Some of them are programs, and would start with JARVIS.
                about["disabled"] = True
                for decided in ("allow", "known"):
                    about.pop(decided, None)
            disk.write(file, json.dumps(content, ensure_ascii=False, indent=2) + "\n")
        except (ValueError, LookupError, TypeError, AttributeError) as error:
            raise NoCopy(f"この控えの {_TOOLS} は使えません。") from error


def _of_that_computer(config: Config) -> dict[str, object]:
    usual = Config()
    gone: dict[str, object] = {
        name: settings.value_of(usual, name) for name in ("mic.device", "voice.device", "home.machine")
    }
    for name in ("models_path", "voice.engine_path", "backup.also"):
        place = str(settings.value_of(config, name))
        if place and not (settings.home() / place).exists():
            gone[name] = ""
    return gone


def _tidy(place: Path) -> None:
    there = _named(place)
    if place != folder():
        # Another computer may put its own there, too.
        there = [(at, file) for at, file in there if _is_from_here(file)]
    forgot, oldest = _forgot(), datetime.now() - _LONGEST
    stay = {file for at, file in there[:_LAST] if at >= forgot}
    periods: tuple[tuple[int, Callable[[datetime], object]], ...] = (
        (_DAYS, lambda at: at.date()),
        (_WEEKS, lambda at: at.isocalendar()[:2]),
    )
    for most, period in periods:
        last: dict[object, Path] = {}
        for at, file in there:
            if at >= max(oldest, forgot):
                last.setdefault(period(at), file)
        stay |= set(list(last.values())[:most])
    for _, file in there:
        if file not in stay:
            with suppress(OSError):
                file.unlink()
    for left in place.glob(f"{_UNFINISHED}*"):
        with suppress(OSError):
            if time.time() - left.stat().st_mtime > 86400:
                shutil.rmtree(left, ignore_errors=True)


def _is_from_here(file: Path) -> bool:
    try:
        return look_into(file).is_from_here
    except NoCopy:
        return False


def _forgot() -> datetime:
    try:
        return datetime.fromisoformat((folder() / _FORGOT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return datetime.min
