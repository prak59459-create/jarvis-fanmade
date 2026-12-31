"""`jarvis mcp`: adds programs with tools and says what they may do, for whoever does without the window."""

import getpass
import json
import sys
import webbrowser
from collections.abc import Iterable, Sequence
from dataclasses import replace
from pathlib import Path

from .. import keys
from ..core.hands import Leave
from ..gateway.permissions import WORDS
from . import book, line
from .book import BookError, Plug
from .line import Line, NotThere, Status

NOTHING = (
    "足した道具はありません。「道具を足す」で足せます"
    "（文字の画面では jarvis.bat mcp add https://… や jarvis.bat mcp add npx -y …）。"
)
BEWARE = {
    True: "ここには、JARVIS が渡した言葉が送られます。信頼できるサービスか、確かめてから足してください。",
    False: "このプログラムは、このパソコンで、あなたと同じことができます。信頼できる人が作ったものか、確かめてから足してください。",
}
_RESTART = "JARVIS が動いていたら、起動し直してください。"


async def choose(wish: str | None, what: Sequence[str], *, name: str = "") -> bool:
    try:
        if wish is None:
            await _show(book.read().values())
        elif not what:
            print(NOTHING if wish == "add" else "名前も書いてください（名前は jarvis.bat mcp で見られます）")
            return False
        elif wish == "add":
            await _add(what, name)
        else:
            await _change(wish, _find(what[0]), what[1:])
    except (BookError, NotThere, keys.KeyStoreError, OSError) as error:
        print(error)
        return False
    return True


def _text(words: Sequence[str]) -> str:
    """What was given as `book.understand` takes it: an address, a command, or a file with the JSON."""
    if len(words) > 1:
        return json.dumps({"command": words[0], "args": words[1:]})
    file = Path(words[0])
    return file.read_text(encoding="utf-8-sig") if file.suffix == ".json" and file.is_file() else words[0]


async def _add(words: Sequence[str], name: str) -> None:
    found = book.understand(_text(words))
    for plug in found:
        plug = replace(plug, name=book.check_name(name if name and len(found) == 1 else plug.name))
        plug, its_keys = book.put_keys_away(plug)
        print(f"\n{plug.name}: {plug.where}\n{BEWARE[bool(plug.url)]}")
        if _ask("足しますか（はい・いいえ）: ").lower() not in ("はい", "y", "yes"):
            print("足していません。")
            continue
        for place in plug.places:
            its_keys[place] = its_keys.get(place) or _secret(place)
        book.add(plug, its_keys)
        await _try(plug)


async def _change(wish: str, plug: Plug, rest: Sequence[str]) -> None:
    match wish:
        case "key":
            for place in plug.places:
                if key := _secret(place):
                    keys.save(book.lock(plug.name, place), key)
            await _try(plug)
        case "signin":
            print("ブラウザでサインインしてください…")
            await line.sign_in(plug, webbrowser.open)
            await _try(plug)
        case "words":
            book.write(replace(plug, words=tuple(rest)))
            print(f"{plug.name} の呼び方: {'、'.join(rest) or 'なし'}。{_RESTART}")
        case "on" | "off":
            book.write(replace(plug, on=wish == "on"))
            print(f"{plug.name} を{'使います' if wish == 'on' else '使わないようにしました'}。{_RESTART}")
        case "remove":
            await line.sign_out(plug)
            book.remove(plug.name)
            print(f"{plug.name} を消しました。{_RESTART}")
        case "allow":
            await _allow(plug, rest)


async def _allow(plug: Plug, rest: Sequence[str]) -> None:
    if len(rest) != 2 or rest[1] not in list(Leave):
        raise BookError(f"例: jarvis.bat mcp allow {plug.name} search auto（値は {' / '.join(Leave)}）")
    there = {known.name: known for known in await line.look(plug)}
    if rest[0] not in there:
        raise BookError(f"「{rest[0]}」という道具はありません（あるのは {', '.join(there)}）")
    book.write(
        book.decide(plug, {rest[0]: Leave(rest[1])}, {known.name: known.print for known in there.values()})
    )
    print(f"{rest[0]}: {WORDS[Leave(rest[1])]}。{_RESTART}")


async def _show(plugs: Iterable[Plug]) -> None:
    lines = [text for plug in plugs for text in about(plug, await _look(plug) if plug.on else None)]
    print("\n".join(lines) or NOTHING)


async def _try(plug: Plug) -> None:
    await _show([plug])
    print(_RESTART)


async def _look(plug: Plug) -> Line:
    """How it is just now."""
    there = Line(plug)
    try:
        there.tools, there.status = await line.look(plug), Status.READY
    except NotThere as error:
        there.status, there.why = error.status, str(error)
    return there


def about(plug: Plug, there: Line | None) -> list[str]:
    """What there is to know about one, line by line."""
    state = "使わない設定です"
    if plug.on:
        state = "つながっていません"
    if there:
        state = there.why or ("つながっています" if there.status is Status.READY else "つないでいます…")
    lines = [f"{plug.name}: {state}（{plug.where}）"]
    if there and there.status in (Status.SIGN_IN, Status.KEY):
        lines.append(
            f"  → jarvis.bat mcp {'signin' if there.status is Status.SIGN_IN else 'key'} {plug.name}"
        )
    for known in there.tools if there else ():
        leave = plug.leave(known.name, known.print)
        lines.append(f"  {WORDS[leave]:　<7} {known.name}  {known.about[:60]}")
    return lines


def _find(name: str) -> Plug:
    plugs = book.read()
    if name not in plugs:
        raise BookError(f"「{name}」はありません（あるのは {'、'.join(plugs) or 'まだ何もありません'}）")
    return plugs[name]


def _ask(question: str) -> str:
    print(question, end="", flush=True)
    return sys.stdin.readline().strip()


def _secret(place: str) -> str:
    question = f"{place} を貼り付けて、Enter（画面には出ません）: "
    return (getpass.getpass(question) if sys.stdin.isatty() else sys.stdin.readline()).strip()
