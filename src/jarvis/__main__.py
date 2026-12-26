"""The command line: `jarvis`, and what sets it up, checks it and measures it."""

import argparse
import asyncio
import io
import logging
import logging.handlers
import sys

from . import config
from .core.cloud import PROVIDERS


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        # Output that goes to a file may be in an old encoding that lacks some characters.
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")
    args = _arguments()
    _start_log()
    try:
        settings = config.load()
        match args.command:
            case "setup":
                from .install import install

                done = asyncio.run(install(settings))
            case "doctor":
                from .doctor import doctor

                done = asyncio.run(doctor(settings))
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

                asyncio.run(App(settings, voice=not args.text).run())
                done = True
    except config.ConfigError as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        # The way to end a conversation, but not to finish a setup.
        done = args.command is None
    sys.exit(0 if done else 1)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="jarvis", description="JARVIS CORE")
    parser.add_argument("--text", action="store_true", help="マイクと声を使わず、文字だけで会話する")
    commands = parser.add_subparsers(dest="command", metavar="命令")
    commands.add_parser("setup", help="足りないモデルなどをダウンロードして、使える状態にする")
    commands.add_parser("doctor", help="必要なものがそろっているか調べる")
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
