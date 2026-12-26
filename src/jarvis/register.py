"""`jarvis key`: gives JARVIS the API key for an AI service, shows which are there, or takes one back."""

import getpass
import os
import sys

from . import keys
from .core.cloud import PROVIDERS, Provider, check_key, internet
from .core.model import ModelError, ModelUnreachable


def show() -> None:
    for provider in PROVIDERS.values():
        if os.environ.get(provider.key_variable):
            state = f"環境変数 {provider.key_variable} にあります"
        else:
            state = "登録済み" if keys.find(provider) else "なし"
        print(f"{provider.id:<12}{state}")
        print(f"            {provider.terms}")
    print("\n登録: jarvis.bat key groq    削除: jarvis.bat key groq --delete")


async def ask_for(provider: Provider) -> bool:
    """Asks for a key, tries it, and keeps it if it works."""
    print(f"{provider.name}: {provider.terms}")
    print(f"APIキーは {provider.key_page} で作れます。")
    key = _ask(
        f"{provider.name} のAPIキーを右クリックで貼り付けて、Enter を押してください（画面には出ません）: "
    ).strip()
    if not key:
        print("何も入力されなかったので、変えていません。")
        return False
    # Where Ctrl+V does not paste, it arrives as a character of its own.
    if not (key.isascii() and key.isprintable()) or " " in key:
        print("APIキーではない文字が入っています。コピーし直して、右クリックで貼り付けてください。")
        return False
    async with internet(provider, key) as http:
        try:
            await check_key(http, provider)
        except ModelUnreachable as error:
            print(f"{provider.name} につながらないので確認できませんでした: {error}")
            print("インターネットにつながっているか確認してから、もう一度実行してください。")
            return False
        except ModelError as error:
            print(f"{provider.name} がこのキーを受け付けませんでした: {error}")
            return False
    try:
        keys.save(provider, key)
    except keys.KeyStoreError as error:
        print(f"{error}\n環境変数 {provider.key_variable} に入れておけば使えます。")
        return False
    print(
        "登録しました。キーは Windows の資格情報マネージャーに入っています。JARVIS を起動し直すと使えます。"
    )
    if os.environ.get(provider.key_variable):
        print(f"ただし、環境変数 {provider.key_variable} のキーが優先されます。")
    return True


def forget(provider: Provider) -> bool:
    try:
        deleted = keys.forget(provider)
    except keys.KeyStoreError as error:
        print(error)
        return False
    print(
        f"{provider.name} のキーを消しました。"
        if deleted
        else f"{provider.name} のキーは登録されていません。"
    )
    return True


def _ask(question: str) -> str:
    if sys.stdin.isatty():
        return getpass.getpass(question)
    return sys.stdin.readline()
