"""`jarvis home`: connects the home and says what JARVIS may use, for whoever does without the window."""

import getpass
import sys
import webbrowser
from collections.abc import Sequence

from .. import config, keys
from ..config import ConfigError
from ..tell import OnTerminal
from . import machine, sign_in
from .deeds import HomeError
from .link import visit

_RESTART = "JARVIS が動いていたら、起動し直してください。"


async def choose(wish: str | None, what: Sequence[str], *, token: bool = False) -> bool:
    try:
        match wish:
            case "connect":
                await _connect(what[0] if what else "", token)
            case "build":
                await _build()
                return True
            case "room":
                config.change({"home.room": " ".join(what)})
            case "use" | "hide":
                await _open_up(what, wish == "use")
            case "off":
                sign_in.disconnect()
                print(f"家電とつながないようにしました。{_RESTART}")
                return True
        await _show()
    except (sign_in.NotConnected, machine.NotBuilt, HomeError, ConfigError, keys.KeyStoreError) as error:
        print(error)
        return False
    return True


async def _connect(url: str, token: bool) -> None:
    if not url:
        print("このネットワークの中で Home Assistant を探しています…")
        before = config.load().home.url
        found = await sign_in.look_for([before] if before else [])
        if not found:
            raise sign_in.NotConnected(
                "Home Assistant が見つかりません。アドレスを付けて、もう一度試してください"
                "（例: jarvis.bat home connect http://192.168.1.20:8123）。"
                "\nまだないときは、jarvis.bat home build で、このパソコンの中に作れます。"
            )
        url = found[0]
    url = sign_in.address(url)
    if not sign_in.is_private(url):
        raise sign_in.NotConnected(sign_in.NOT_PRIVATE)
    key = _ask("Home Assistant で作ったトークンを貼り付けて、Enter（画面には出ません）: ") if token else ""
    if not key:
        print(f"{url} の画面をブラウザで開きます。サインインしたら、ここに戻ってください…")
    await sign_in.connect(url, webbrowser.open, key)
    print(f"つながりました。{_RESTART}\n")


async def _build() -> None:
    folder = config.load().folders.home
    if why := machine.trouble(folder):
        raise machine.NotBuilt(why)
    url = await machine.build(folder, OnTerminal())
    config.change({"home.machine": True})
    webbrowser.open(url)
    print(
        "\nできました。ブラウザで、名前とパスワードを決めてください。"
        "Home Assistant の画面で家電を足したら、jarvis.bat home connect でつなぎます。"
    )


async def _open_up(things: Sequence[str], now: bool) -> None:
    home, key = _there()
    async with visit(home.url, key) as link:
        known = {thing["id"] for thing in await link.everything()}
        if missing := [id for id in things if id not in known]:
            raise HomeError(f"ありません: {'、'.join(missing)}（名前は jarvis.bat home で見られます）")
        await link.open_up(things, now)


async def _show() -> None:
    if not config.load().home.url:
        print("家電: つながっていません（つなぐには: jarvis.bat home connect）")
        return
    home, key = _there()
    async with visit(home.url, key) as link:
        things = await link.everything()
        print(f"「{link.name}」とつながっています（{home.url}）。JARVIS がいる部屋: {home.room or '未設定'}")
    print("\n✓ の付いたものを、JARVIS に使わせています。")
    for thing in sorted(things, key=lambda t: (t["room"], t["kind"], t["name"])):
        room = f"{thing['room']}の" if thing["room"] else ""
        print(f"  {'✓' if thing['open'] else ' '} {thing['id']:<40} {room}{thing['name']}（{thing['kind']}）")
    print("\n変えるには: jarvis.bat home use light.living  /  jarvis.bat home hide light.living")


def _there() -> tuple[config.HomeConfig, str]:
    home, key = config.load().home, keys.find(sign_in.KEY)
    if not home.url or not key:
        raise sign_in.NotConnected("家電は、まだつながっていません（つなぐには: jarvis.bat home connect）")
    return home, key


def _ask(question: str) -> str:
    return (getpass.getpass(question) if sys.stdin.isatty() else sys.stdin.readline()).strip()
