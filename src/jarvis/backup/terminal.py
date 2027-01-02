"""`jarvis backup`: the copies of the memory and the settings, for whoever does without the window.

It also works while the settings can't be read, for then it is needed most.
"""

from collections.abc import Sequence
from pathlib import Path

from .. import autostart
from .. import config as settings
from ..config import ConfigError
from . import copies
from .copies import Copy, NoCopy

_RESTART = "JARVIS が動いていたら、起動し直してください。"
_KEYS = (
    "API キー、家電や道具のキー、iPad のコードは入っていません。入れ直してください。"
    "足した道具は、使うようにするまで動きません（jarvis.bat mcp on 名前）。"
)


def choose(wish: str | None, what: Sequence[str], *, setup: bool = False) -> bool:
    """`setup`: the settings are to go back, too."""
    given = " ".join(what)
    try:
        if wish in ("restore", "drop", "save", "load", "also") and not given:
            print(_MISSING[wish])
            return False
        match wish:
            case None:
                _show()
            case "now":
                print(f"作りました: {copies.make().file}")
            case "restore":
                _go_back(_the(given), memory=True, setup=setup)
            case "drop":
                copy = _the(given)
                copies.drop([copy], _also())
                print(f"{copy.called} の控えを消しました。")
            case "save":
                print(f"書き出しました: {copies.write_out(Path(given))}")
            case "load":
                copy = copies.look_into(Path(given))
                _go_back(copy, memory=copy.has_memory, setup=copy.has_setup)
            case "settings":
                _settings_back()
            case "also":
                _put_also(given)
            case _:
                settings.change({"backup.daily": wish == "on"})
                print(f"{'毎日作ります' if wish == 'on' else '毎日は作りません'}。{_RESTART}")
    except (NoCopy, ConfigError, OSError) as error:
        print(error)
        return False
    return True


_MISSING = {
    "restore": "どの控えか、番号を書いてください（番号は jarvis.bat backup で見られます）",
    "drop": "どの控えか、番号を書いてください（番号は jarvis.bat backup で見られます）",
    "save": r"書き出すファイルを書いてください。例: jarvis.bat backup save E:\JARVIS.zip",
    "load": r"読み込むファイルを書いてください。例: jarvis.bat backup load E:\JARVIS.zip",
    "also": r"置く場所を書いてください。例: jarvis.bat backup also E:\JARVIS（やめるには off）",
}


def _show() -> None:
    try:
        backup = settings.load().backup
        print(f"毎日の控え: {'オン' if backup.daily else 'オフ'}　ほかの場所: {backup.also or 'なし'}")
    except ConfigError as error:
        print(error)
        if since := copies.former_settings():
            print(f"前の設定（{since:%Y-%m-%d}）に戻すには: jarvis.bat backup settings")
    there = copies.there_are()
    if not there:
        print("控えはまだありません。今すぐ作るには: jarvis.bat backup now")
        return
    print()
    for number, copy in enumerate(there, 1):
        about = f"覚えていること {copy.notes} 件、予約 {copy.rules} 件、{copies.how_big(copy.size)}"
        print(f"  {number:>2}  {copy.made:%Y-%m-%d %H:%M}  {about}")
    print("\n記憶を戻すには: jarvis.bat backup restore 番号（設定も戻すなら --settings を付ける）")


def _the(number: str) -> Copy:
    there = copies.there_are()
    if not number.isdecimal() or not 1 <= int(number) <= len(there):
        raise NoCopy(f"{number} 番の控えはありません（番号は jarvis.bat backup で見られます）")
    return there[int(number) - 1]


def _go_back(copy: Copy, *, memory: bool, setup: bool) -> None:
    with autostart.only_one(settings.home() / "data"):
        copies.take_back(copy, memory=memory, setup=setup)
    print(f"{copy.called} の控えに戻しました。その前の状態も、控えに残してあります。")
    if setup and not copy.is_from_here:
        print(_KEYS)


def _settings_back() -> None:
    since = copies.former_settings()
    if not since:
        raise NoCopy("前の設定は残っていません。")
    with autostart.only_one(settings.home() / "data"):
        copies.settings_back()
    print(f"{since:%Y-%m-%d} の設定に戻しました。その前の config.toml は、config.toml.broken-… にあります。")


def _put_also(place: str) -> None:
    if place == "off":
        settings.change({"backup.also": ""})
        print(f"ほかの場所には置きません。{_RESTART}")
        return
    there = Path(place).absolute()
    copies.begin_also(there)
    settings.change({"backup.also": str(there)})
    print(f"{there} にも置きます。{_RESTART}")


def _also() -> Path | None:
    also = settings.load().backup.also
    return Path(also) if also else None
