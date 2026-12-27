"""`jarvis key`: gives JARVIS the API key for an AI service, shows which are there, or takes one back."""

import getpass
import os
import sys

from . import keys
from .core.cloud import PROVIDERS, Provider, check_key, internet
from .core.model import ModelError, ModelUnreachable


class NotRegistered(Exception):
    """The key is not kept; the message says why, for the user."""


def state(provider: Provider) -> str:
    """Whether there is a key, and where it comes from."""
    if os.environ.get(provider.key_variable):
        return f"環境変数 {provider.key_variable} にあります"
    return "登録済み" if keys.find(provider) else "なし"


def show() -> None:
    for provider in PROVIDERS.values():
        print(f"{provider.id:<12}{state(provider)}")
        print(f"            {provider.terms}")
    print("\n登録: jarvis.bat key groq    削除: jarvis.bat key groq --delete")


async def ask_for(provider: Provider) -> bool:
    """Asks for a key, tries it, and keeps it if it works."""
    print(f"{provider.name}: {provider.terms}")
    print(f"APIキーは {provider.key_page} で作れます。")
    key = _ask(
        f"{provider.name} のAPIキーを右クリックで貼り付けて、Enter を押してください（画面には出ません）: "
    )
    try:
        print(await register(provider, key))
    except NotRegistered as error:
        print(error)
        return False
    print("JARVIS を起動し直すと使えます。")
    return True


async def register(provider: Provider, key: str) -> str:
    """Tries a key, and keeps it if it works. What comes back is for the user."""
    key = key.strip()
    if not key:
        raise NotRegistered("何も入力されなかったので、変えていません。")
    # Where Ctrl+V does not paste, it arrives as a character of its own.
    if not (key.isascii() and key.isprintable()) or " " in key:
        raise NotRegistered("APIキーではない文字が入っています。コピーし直して、貼り付けてください。")
    async with internet(provider, key) as http:
        try:
            await check_key(http, provider)
        except ModelUnreachable as error:
            raise NotRegistered(
                f"{provider.name} につながらないので確認できませんでした: {error}\n"
                "インターネットにつながっているか確認してから、もう一度試してください。"
            ) from error
        except ModelError as error:
            raise NotRegistered(f"{provider.name} がこのキーを受け付けませんでした: {error}") from error
    try:
        keys.save(provider, key)
    except keys.KeyStoreError as error:
        raise NotRegistered(f"{error}\n環境変数 {provider.key_variable} に入れておけば使えます。") from error
    done = "登録しました。キーは Windows の資格情報マネージャーに入っています。"
    if os.environ.get(provider.key_variable):
        done += f"\nただし、環境変数 {provider.key_variable} のキーが優先されます。"
    return done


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
