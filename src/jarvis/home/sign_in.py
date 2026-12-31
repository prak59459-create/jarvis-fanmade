"""Finds Home Assistant and gets a key for it.

The user signs in on the page of Home Assistant itself, in their own browser, so
JARVIS never sees the password. What it gets there is only used to ask for a
key of its own, which shows up in the profile of the user as "JARVIS" and can
be taken back there at any time.
"""

import asyncio
import html
import ipaddress
import json
import logging
import re
import secrets
from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from websockets.exceptions import WebSocketException

from .. import config, keys
from ..config import HomeConfig
from .link import Refused, open_line

log = logging.getLogger(__name__)

KEY = keys.Lock("home assistant", "HOME_ASSISTANT_TOKEN")

# A Home Assistant OS that was set up since August 2026 is at the usual port of web pages. All others are here.
PORT = 8123
# Where it is found if nobody has changed anything: by its own name, or on this computer.
_USUAL = ("homeassistant.local", "homeassistant", "127.0.0.1")
_NAME = "JARVIS"
_TEN_YEARS = 3650
# So long the user may take on the page of Home Assistant.
_PATIENCE = 600.0
_LIMIT = 10.0
_LOOK = 4.0
_BACK = "/jarvis"
NOT_PRIVATE = (
    "このアドレスは暗号化されていないので、キーを盗み見られるおそれがあります。"
    "https で始まるアドレスを使ってください。"
)


class NotConnected(Exception):
    """There is no key; the message says why, for the user."""


@dataclass(frozen=True)
class Found:
    url: str
    # What the home is called there. Only known once somebody has signed in.
    name: str = ""


def address(typed: str) -> str:
    """What somebody has typed, as an address: 「192.168.1.20」 is enough."""
    text = typed.strip()
    if not text:
        raise NotConnected("アドレスを入力してください。")
    if "://" not in text:
        text = f"http://{text}"
    try:
        parts = urlsplit(text)
        host, port = parts.hostname, parts.port
    except ValueError as error:
        raise NotConnected("アドレスが正しくありません。") from error
    if parts.scheme not in ("http", "https") or not host or not re.fullmatch(r"[\w.:-]+", host):
        raise NotConnected("アドレスが正しくありません。例: http://homeassistant.local")
    shown = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{shown}{f':{port}' if port else ''}"


async def is_there(url: str) -> bool:
    """Whether that is Home Assistant."""
    try:
        async with _browser(_LOOK) as http:
            answer = await http.get(f"{url}/manifest.json")
            return answer.is_success and answer.json().get("name") == "Home Assistant"
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, AttributeError):
        return False


async def look_for(others: Iterable[str] = ()) -> list[str]:
    """Where in this house Home Assistant answers. The same one may be there under several names."""
    return await _answering([*others, *(way for host in _USUAL for way in _ways(f"http://{host}"))])


async def sign_in(url: str, open_page: Callable[[str], object]) -> str:
    """Lets the user sign in in the browser, and returns the key for JARVIS."""
    if not await _is_set_up(url):
        open_page(url)
        raise NotConnected(
            "Home Assistant の最初の設定が、まだ終わっていません。開いた画面で設定を終えてから、もう一度つないでください。"
        )
    state = secrets.token_urlsafe(24)
    async with _door(state) as (here, code):
        me = f"{here}/"
        asks = {
            "response_type": "code",
            "client_id": me,
            "redirect_uri": f"{here}{_BACK}",
            "state": state,
        }
        open_page(f"{url}/auth/authorize?{urlencode(asks)}")
        try:
            async with asyncio.timeout(_PATIENCE):
                given = await code
        except TimeoutError as error:
            raise NotConnected(
                "時間がたったので、やめました。もう一度「つなぐ」を押してください。"
            ) from error
        return await _own_key(url, given, me)


async def try_key(url: str, token: str) -> str:
    """Tries a key; what comes back is the name of the home."""
    try:
        async with open_line(url, token) as line:
            await line.send(json.dumps({"id": 1, "type": "get_config"}))
            async with asyncio.timeout(_LIMIT):
                told = json.loads(await line.recv())
            return str((told.get("result") or {}).get("location_name", ""))
    except Refused as error:
        raise NotConnected("Home Assistant がこのキーを受け付けませんでした。") from error
    except (OSError, WebSocketException, TimeoutError, ValueError) as error:
        raise NotConnected(f"{url} の Home Assistant につながりません: {error}") from error


async def connect(url: str, open_page: Callable[[str], object], token: str = "") -> HomeConfig:
    """Gets a key, or tries the one that was given, and keeps it. From then on JARVIS gets in."""
    url = address(url)
    there = await _answering(_ways(url))
    if not there:
        raise NotConnected(
            f"{url} に Home Assistant が見つかりません。動いているか、同じネットワークにあるか確かめてください。"
        )
    url = there[0]
    token = token.strip() or await sign_in(url, open_page)
    await try_key(url, token)
    try:
        keys.save(KEY, token)
    except keys.KeyStoreError as error:
        raise NotConnected(f"{error}\n環境変数 {KEY.key_variable} に入れておけば使えます。") from error
    return config.change({"home.url": url}).home


def disconnect() -> HomeConfig:
    """JARVIS forgets its key. In Home Assistant it is still listed in the profile of the user."""
    keys.forget(KEY)
    return config.change({"home.url": ""}).home


def is_private(url: str) -> bool:
    """Whether what is said to that address stays in the house, even if it is not encrypted."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (
        parts.scheme == "https"
        or "." not in host
        or host.endswith((".local", ".lan", ".home.arpa", ".internal"))
    ):
        return True
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


# The way there


def _ways(url: str) -> list[str]:
    """That address, and the one at the other of the two usual ports."""
    parts = urlsplit(url)
    if parts.scheme == "https" or parts.port not in (None, PORT):
        return [url]
    return [url, url.removesuffix(f":{PORT}") if parts.port else f"{url}:{PORT}"]


async def _answering(urls: Iterable[str]) -> list[str]:
    urls = list(dict.fromkeys(urls))
    there = await asyncio.gather(*(is_there(url) for url in urls))
    return [url for url, is_it in zip(urls, there, strict=True) if is_it]


async def _is_set_up(url: str) -> bool:
    """Whether anybody has an account there already. Without one there is nothing to sign in to."""
    try:
        async with _browser(_LIMIT) as http:
            answer = await http.get(f"{url}/api/onboarding")
            # It is only there until everything is set up.
            steps = answer.json() if answer.is_success else []
            return all(step["done"] for step in steps if step["step"] == "user")
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return True


async def _own_key(url: str, code: str, me: str) -> str:
    """Trades what the browser has brought for a key that lasts."""
    async with _browser(_LIMIT) as http:
        try:
            answer = await http.post(
                f"{url}/auth/token", data={"grant_type": "authorization_code", "code": code, "client_id": me}
            )
            answer.raise_for_status()
            given = answer.json()
            access, refresh = str(given["access_token"]), str(given["refresh_token"])
        except (httpx.HTTPError, ValueError, KeyError) as error:
            raise NotConnected(f"Home Assistant からキーをもらえませんでした: {error}") from error
        try:
            return await _long_lived(url, access)
        finally:
            # That one has done its duty.
            try:
                await http.post(f"{url}/auth/token", data={"action": "revoke", "token": refresh})
            except httpx.HTTPError as error:
                log.info("the first key was not given back: %s", error)


async def _long_lived(url: str, access: str) -> str:
    said = "?"
    try:
        async with open_line(url, access) as line:
            # There may be a key of that name from before.
            for number, name in enumerate((_NAME, f"{_NAME} {datetime.now():%Y-%m-%d %H:%M:%S}"), 1):
                asked = {"type": "auth/long_lived_access_token", "client_name": name, "lifespan": _TEN_YEARS}
                await line.send(json.dumps({"id": number, **asked}))
                async with asyncio.timeout(_LIMIT):
                    told = json.loads(await line.recv())
                if told.get("success"):
                    return str(told["result"])
                said = str((told.get("error") or {}).get("message", "?"))
    except (OSError, WebSocketException, TimeoutError, ValueError, Refused) as error:
        said = str(error)
    raise NotConnected(f"Home Assistant がキーを作れませんでした: {said}")


@asynccontextmanager
async def _door(state: str) -> AsyncIterator[tuple[str, asyncio.Future[str]]]:
    """A page on this computer to which the browser comes back, and the code that it brings along."""
    code: asyncio.Future[str] = asyncio.get_running_loop().create_future()

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(_LIMIT):
                asked = (await reader.readline()).decode("latin-1").split()
                while (await reader.readline()).strip():
                    pass
            status, title, text = _take(asked[1] if len(asked) > 1 else "", state, code)
            writer.write(_page(status, title, text))
            await writer.drain()
        except (OSError, TimeoutError, ValueError) as error:
            log.info("somebody was at the door: %s", error)
        finally:
            writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    async with server:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", code
        # What is on its way to the browser still gets there.
        await asyncio.sleep(0.2)


def _take(path: str, state: str, code: asyncio.Future[str]) -> tuple[str, str, str]:
    parts = urlsplit(path)
    given = {name: values[0] for name, values in parse_qs(parts.query).items()}
    if parts.path != _BACK or not secrets.compare_digest(given.get("state", ""), state):
        return "404 Not Found", "ここには何もありません", ""
    if code.done():
        return "200 OK", "この画面は閉じてください", ""
    if not given.get("code"):
        code.set_exception(NotConnected("Home Assistant で、つなぐのをやめました。"))
        return "200 OK", "つないでいません", "JARVIS の画面に戻ってください。"
    code.set_result(given["code"])
    return "200 OK", "JARVIS とつながりました", "この画面は閉じて、JARVIS の画面に戻ってください。"


def _page(status: str, title: str, text: str) -> bytes:
    body = (
        '<!DOCTYPE html><html lang="ja"><meta charset="utf-8">'
        f"<title>{html.escape(title)}</title>"
        "<style>body{background:#080d16;color:#e8f0fa;font:16px/1.7 'Yu Gothic UI',sans-serif;"
        "display:grid;place-content:center;min-height:90vh;text-align:center}h1{color:#5ed0f5;font-size:24px}</style>"
        f"<h1>{html.escape(title)}</h1><p>{html.escape(text)}</p></html>"
    ).encode()
    head = (
        f"HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {len(body)}\r\n"
        "Cache-Control: no-store\r\nReferrer-Policy: no-referrer\r\nConnection: close\r\n\r\n"
    )
    return head.encode() + body


def _browser(limit: float) -> httpx.AsyncClient:
    # It is in the same house: no proxy knows the way.
    return httpx.AsyncClient(timeout=limit, trust_env=False)
