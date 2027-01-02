"""What can be typed instead of being clicked: whatever the window can do, a line of text can do too."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from . import config as settings
from .config import ConfigError
from .core.events import Outcome
from .core.hands import CannotDo, Deed, Leave
from .core.text import fold
from .gateway.permissions import PERMISSIONS, WORDS
from .home import talk
from .memory.notes import Kind
from .plugs import book, terminal
from .routines import talk as later
from .routines.rules import Kind as RuleKind
from .routines.times import length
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
    latest = next((str(entry.id) for entry, can_undo in await app.record() if can_undo), "")
    if not (number or latest):
        return "元に戻せる操作がありません。"
    return await _done(app, app.undoing, number or latest, "番号は /record で見られます（例: /undo 12）")


async def _done(app: "App", find: Callable[[int], Deed], number: str, where: str) -> str:
    """Does this with what has the number, and says what has become of it. `where`: how to find out the number."""
    if not number.isdecimal():
        return where
    try:
        return await app.perform(find(int(number)))
    except CannotDo as why:
        return str(why)


async def _timer(app: "App", wish: str) -> str:
    if wish:
        try:
            return await app.plan_later(wish)
        except CannotDo as why:
            return str(why)
    now, lines = datetime.now(), []
    for rule in app.rules:
        how = "" if rule.active else "（止めています）"
        if rule.kind is RuleKind.TIMER and rule.due:
            how = f"（あと{length(max(0.0, (rule.due - now).total_seconds()))}）"
        lines.append(f"{rule.id:>5}  {later.called(rule, now)}{how}")
    return "\n".join(lines) or "予約はありません（足すには、例: /timer 平日の7時に起こして）"


async def _cancel(app: "App", number: str) -> str:
    return await _done(app, app.cancelling, number, "番号は /timer で見られます（例: /cancel 3）")


async def _pause(app: "App", number: str) -> str:
    rule = next((rule for rule in app.rules if str(rule.id) == number), None)
    if rule is None:
        return "番号は /timer で見られます（例: /pause 3）"
    app.pause_rule(rule.id, rule.active)
    return f"{later.called(rule, datetime.now())}を、{'止めておきます' if rule.active else 'また使います'}。"


async def _memory(app: "App", wanted: str) -> str:
    kept = await app.kept()
    lines = [
        f"{note.id:>5}  {'［話し方］' if note.kind is Kind.HOW else ''}{note.text}"
        f"{'（クラウドにも伝える）' if note.shared else ''}"
        for note in sorted(kept.notes, key=lambda note: (note.kind is not Kind.HOW, -note.at))
        if fold(wanted) in fold(note.text)
    ]
    if kept.documents or kept.unread:
        unread = f"（残り{kept.unread}件を読んでいます）" if kept.unread else ""
        lines.append(f"       調べられる書類: {kept.documents}件{unread}")
    return "\n".join(lines) or "何も覚えていません（覚えさせるには、例: 妹の誕生日は5月3日、覚えておいて）"


async def _forget(app: "App", number: str) -> str:
    return await _done(app, app.forgetting, number, "番号は /memory で見られます（例: /forget 5）")


async def _history(app: "App", number: str) -> str:
    past = await app.requests()
    if number:
        one = next((one for one in past if str(one.id) == number), None)
        if one is None:
            return "番号は /history で見られます（例: /history 8）"
        pages = [f"出典: {title}  {address}" for title, address in one.pages]
        return "\n".join([one.asked, "", one.answer or "答えはありません。", *pages])
    lines = []
    for one in past[:_SHOWN]:
        took = f"、{length(one.took)}" if one.outcome is Outcome.DONE else ""
        when = datetime.fromtimestamp(one.began)
        lines.append(f"{one.id:>5}  {when:%m/%d %H:%M}  {_MARKS[one.outcome]} {one.asked}（{one.who}{took}）")
    return "\n".join(lines) or "まだ何も頼まれていません。"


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
    Command("/timer", "[いつ何を]", "予約を見る・足す（例: /timer 平日の7時に起こして）", _timer),
    Command("/cancel", "番号", "予約を取り消す", _cancel),
    Command("/pause", "番号", "予約を止めておく・また使う", _pause),
    Command("/memory", "[言葉]", "覚えていることを見る・探す", _memory),
    Command("/forget", "番号", "覚えていることを消す", _forget),
    Command("/history", "[番号]", "頼んだことと、その答えを見る", _history),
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
