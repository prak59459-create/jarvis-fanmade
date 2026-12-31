"""What can be typed instead of being clicked: whatever the window can do, a line of text can do too."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from . import config as settings
from .config import ConfigError
from .core.hands import Leave
from .gateway.permissions import PERMISSIONS, WORDS
from .gateway.record import Outcome
from .home import talk
from .plugs import book, terminal
from .voice.listener import Mode

if TYPE_CHECKING:
    from .app import App

_SHOWN = 20
_MARKS = {Outcome.DONE: "✓", Outcome.FAILED: "✗", Outcome.STOPPED: "–"}


@dataclass(frozen=True)
class Command:
    # As it is typed, and what may come after it
    name: str
    takes: str
    about: str
    # What comes back is shown to the user.
    run: Callable[["App", str], Awaitable[str]]


async def _mute(app: "App", _: str) -> str:
    app.switch_microphone(Mode.OFF)
    return ""


async def _stop(app: "App", _: str) -> str:
    await app.halt()
    return ""


async def _model(app: "App", wish: str) -> str:
    return app.who_there_is() if app.choose(wish) else ""


async def _usage(app: "App", _: str) -> str:
    return app.usage()


async def _home(app: "App", _: str) -> str:
    house = app.house
    if house is None:
        return "家電は、まだつながっていません（つなぐには: jarvis.bat home connect）"
    return "\n".join(talk.listing(house.things.values())) or "使える家電がありません。"


async def _record(app: "App", _: str) -> str:
    lines = []
    for entry, can_undo in (await app.record())[:_SHOWN]:
        when = datetime.fromtimestamp(entry.at)
        undo = "  /undo で戻せます" if can_undo else ""
        why = f": {entry.said}" if entry.outcome is Outcome.FAILED else ""
        lines.append(f"{entry.id:>5}  {when:%m/%d %H:%M}  {_MARKS[entry.outcome]} {entry.what}{why}{undo}")
    return "\n".join(lines) or "まだ何もしていません。"


async def _undo(app: "App", number: str) -> str:
    if number and not number.isdigit():
        return "番号は /record で見られます（例: /undo 12）"
    latest = next((entry.id for entry, can_undo in await app.record() if can_undo), None)
    if (wanted := int(number) if number else latest) is None:
        return "元に戻せる操作がありません。"
    app.take_back(wanted)
    return ""


async def _allow(app: "App", wish: str) -> str:
    words = wish.split()
    if len(words) == 2:
        try:
            app.allow(settings.change({f"allow.{words[0]}": words[1]}).allow)
        except ConfigError as error:
            return str(error)
    lines = []
    for one in PERMISSIONS:
        now = Leave(getattr(app.allowed, one.id))
        choices = " / ".join(choice.value for choice in one.choices)
        lines.append(f"{one.id:<10}{one.name}: {WORDS[now]}（{now.value}）  選べる値: {choices}")
        lines.append(f"{'':<10}{one.about}")
    return "\n".join([*lines, "変えるには: /allow home ask"])


async def _pc(app: "App", _: str) -> str:
    machine = app.computer.machine
    return "\n\n".join(await asyncio.gather(*map(asyncio.to_thread, (machine.report, machine.busiest))))


async def _mcp(app: "App", _: str) -> str:
    try:
        plugs = book.read().values()
    except book.BookError as error:
        return str(error)
    lines = [line for plug in plugs for line in terminal.about(plug, app.plugged.get(plug.name))]
    return "\n".join(lines) or terminal.NOTHING


COMMANDS = (
    Command("/mute", "", "マイクを完全に切る・入れる", _mute),
    Command("/stop", "", "話も作業も止める（「ストップ」でも同じ）", _stop),
    Command("/model", "[名前]", "答える AI を見る・切り替える（例: /model gemini、/model local）", _model),
    Command("/usage", "", "クラウドの AI を使った回数を見る", _usage),
    Command("/home", "", "家電が今どうなっているかを見る", _home),
    Command("/pc", "", "パソコンの状態と、よく使っているアプリを見る", _pc),
    Command("/mcp", "", "足した道具（MCP）を見る", _mcp),
    Command("/record", "", "JARVIS が操作したことの記録を見る", _record),
    Command("/undo", "[番号]", "操作を元に戻す（「元に戻して」でも同じ）", _undo),
    Command("/allow", "[種類 値]", "操作の許可を見る・変える（例: /allow home ask）", _allow),
)


def find(line: str) -> tuple[Command, str] | None:
    """The command in a line, and what comes after it."""
    name, _, rest = line.partition(" ")
    return next(((command, rest.strip()) for command in COMMANDS if command.name == name), None)


def listed() -> str:
    lines = [f"{f'{c.name} {c.takes}'.strip():<24}{c.about}" for c in COMMANDS]
    return "\n".join([*lines, f"{'/quit':<24}終了"])
