"""The way in: the window of JARVIS, and the commands that set it up, check it and measure it."""

import argparse
import asyncio
import ctypes
import io
import logging
import logging.handlers
import sys

from . import autostart, config
from .core.cloud import PROVIDERS


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        # Output that goes to a file may be in an old encoding that lacks some characters.
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")
    args = _arguments()
    _start_log()
    try:
        if not args.command and not args.console:
            sys.exit(_open_window(args))
        if args.command == "backup":
            from .backup import terminal as backup

            sys.exit(0 if backup.choose(args.wish, args.what, setup=args.settings) else 1)
        settings = config.load()
        match args.command:
            case "setup":
                from .install import install

                done = asyncio.run(install(settings))
            case "doctor":
                from .doctor import doctor

                done = asyncio.run(doctor(settings))
            case "mic":
                from .hearing import try_out

                with autostart.only_one(config.home() / "data"):
                    done = asyncio.run(try_out(settings))
            case "autostart":
                done = autostart.choose(args.switch)
            case "ipad":
                from .ipad import terminal

                done = terminal.choose(args.wish)
            case "home":
                from .home import terminal as at_home

                done = asyncio.run(at_home.choose(args.wish, args.what, token=args.token))
            case "mcp":
                from .plugs import terminal as plugs

                done = asyncio.run(plugs.choose(args.wish, args.what, name=args.name))
            case "bench":
                from .bench import bench

                done = asyncio.run(bench(settings, soak=args.soak))
            case "compare":
                from .compare import compare

                done = asyncio.run(compare(settings, args.models, download=args.download))
            case "key":
                from . import register

                done = True
                if args.service is None:
                    register.show()
                elif args.delete:
                    done = register.forget(PROVIDERS[args.service])
                else:
                    done = asyncio.run(register.ask_for(PROVIDERS[args.service]))
            case _:
                from .app import App
                from .backup import copies

                copies.keep_settings()
                with autostart.only_one(config.home() / "data"):
                    asyncio.run(App(settings, voice=not args.text, standby=args.standby).run())
                done = True
    except config.ConfigError as error:
        sys.exit(str(error))
    except autostart.AlreadyRunning:
        sys.exit("JARVIS はもう動いています。先にそちらを終了してください（/quit）。")
    except KeyboardInterrupt:
        # The way to end a conversation, but not to finish a setup.
        done = args.command is None
    sys.exit(0 if done else 1)


def _open_window(args: argparse.Namespace) -> int:
    try:
        from .window.start import run

        return run(voice=not args.text, standby=args.standby, prepare=args.setup)
    except Exception as error:
        # On a computer without a screen, for one. There is no terminal in which it could be seen.
        logging.getLogger(__name__).exception("no window")
        why = f"画面を開けません: {error}\n文字だけの画面で使うには: jarvis.bat --console"
        if sys.platform == "win32" and not sys.stderr:
            ctypes.windll.user32.MessageBoxW(None, why, "JARVIS", 0x10)
        sys.exit(why)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="jarvis", description="JARVIS CORE")
    parser.add_argument("--console", action="store_true", help="窓を開かず、文字だけの画面で使う")
    parser.add_argument("--setup", action="store_true", help="「準備と点検」を開く")
    parser.add_argument("--text", action="store_true", help="マイクと声を使わず、文字だけで会話する")
    parser.add_argument("--standby", action="store_true", help="会話を始めずに、呼ばれるのを待つ")
    commands = parser.add_subparsers(dest="command", metavar="命令")
    commands.add_parser("setup", help="足りないモデルなどをダウンロードして、使える状態にする")
    commands.add_parser("doctor", help="必要なものがそろっているか調べる")
    commands.add_parser("mic", help="呼びかけと拍手が聞こえるか、一緒に確かめる")
    switch = commands.add_parser("autostart", help="Windows にサインインしたときに起動する・しない")
    switch.add_argument(
        "switch", nargs="?", choices=("on", "off"), metavar="on/off", help="省くと今の設定を表示"
    )
    ipad = commands.add_parser("ipad", help="iPad をつなげるようにして、つなぐための QR コードを出す")
    ipad.add_argument(
        "wish",
        nargs="?",
        choices=("on", "off", "new"),
        metavar="on/off/new",
        help="new はコードを作り直す。省くと今のコードを表示",
    )
    home = commands.add_parser("home", help="家電（Home Assistant）をつなぐ・見る・使わせるものを選ぶ")
    home.add_argument(
        "wish",
        nargs="?",
        choices=("connect", "build", "room", "use", "hide", "off"),
        metavar="connect/build/room/use/hide/off",
        help="つなぐ・このパソコンに作る・いる部屋・使わせる・使わせない・つながない。省くと一覧を表示",
    )
    home.add_argument(
        "what",
        nargs="*",
        metavar="値",
        help="アドレス（connect）、部屋の名前（room）、家電の ID（use・hide）",
    )
    home.add_argument(
        "--token", action="store_true", help="ブラウザの代わりに、Home Assistant で作ったトークンでつなぐ"
    )
    mcp = commands.add_parser("mcp", help="ほかのサービスやプログラムの道具（MCP）を足す・見る・消す")
    mcp.add_argument(
        "wish",
        nargs="?",
        choices=("add", "key", "signin", "allow", "words", "on", "off", "remove"),
        metavar="add/key/signin/allow/words/on/off/remove",
        help="足す・キーを入れる・サインインする・確認のしかた・呼び方・使う・使わない・消す。省くと一覧を表示",
    )
    mcp.add_argument(
        "what",
        nargs=argparse.REMAINDER,
        metavar="値",
        help="アドレスかコマンドか JSON のファイル（add）、名前と、その後に決めること（ほか）",
    )
    mcp.add_argument("--name", default="", metavar="名前", help="足すときに付ける名前（add の前に書く）")
    backup = commands.add_parser("backup", help="記憶と設定の控えを作る・見る・戻す・ほかのパソコンに移す")
    backup.add_argument(
        "wish",
        nargs="?",
        choices=("now", "restore", "settings", "drop", "save", "load", "also", "on", "off"),
        metavar="now/restore/settings/drop/save/load/also/on/off",
        help="作る・戻す・前の設定に戻す・消す・書き出す・読み込む・ほかの場所にも置く・毎日作る・作らない。"
        "省くと一覧を表示",
    )
    backup.add_argument(
        "what",
        nargs="*",
        metavar="値",
        help="番号（restore・drop）、ファイル（save・load）、フォルダ（also）",
    )
    backup.add_argument("--settings", action="store_true", help="restore で、記憶だけでなく設定も戻す")
    bench = commands.add_parser("bench", help="速さとメモリ使用量を測る")
    bench.add_argument(
        "--soak", type=float, default=0, metavar="分", help="続けて動かしてメモリの増え方も測る"
    )
    compare = commands.add_parser("compare", help="本格処理用のモデルの候補を、このパソコンで比べる")
    compare.add_argument(
        "models", nargs="*", metavar="モデル", help="比べる Ollama のモデル（省くと候補全部）"
    )
    compare.add_argument(
        "--download", action="store_true", help="入っていない候補をダウンロードしてから比べる"
    )
    key = commands.add_parser("key", help="クラウドの AI の API キーを登録する・見る・消す")
    key.add_argument(
        "service", nargs="?", choices=list(PROVIDERS), metavar="サービス", help="、".join(PROVIDERS)
    )
    key.add_argument("--delete", action="store_true", help="登録したキーを消す")
    return parser.parse_args()


def _start_log() -> None:
    folder = config.home() / "data" / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        folder / "jarvis.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.WARNING, handlers=[handler])
    logging.getLogger("jarvis").setLevel(logging.INFO)


if __name__ == "__main__":
    main()
