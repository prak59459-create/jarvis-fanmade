"""The line to one program with tools: how it is opened, what is there, and how a tool is used.

The package that speaks the protocol takes a second to load. Whoever has no
such programs never waits for it.
"""

import asyncio
import hashlib
import importlib
import json
import logging
import secrets
import shutil
import time
from collections.abc import AsyncIterator, Callable, Iterator, Mapping, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import config, keys
from ..core.hands import CannotDo
from . import book
from .book import Plug

if TYPE_CHECKING:
    from mcp import Client

log = logging.getLogger(__name__)

_FIRST_WAIT, _LONGEST_WAIT = 2.0, 300.0
# What has run for so long may have ended by accident.
_LASTS = 60.0
# Some programs are downloaded when they are started for the first time.
_BEGINS_WITHIN = 180.0
_ANSWERS_WITHIN = 120.0
# Now and then it looks whether the program is still there, and whether its tools are the same.
_LOOKS_HERE, _LOOKS_FAR = 30.0, 300.0
_LONGEST_FIND = 4000
_LONGEST_LOG = 1_000_000


class Status(StrEnum):
    CONNECTING = "connecting"
    READY = "ready"
    # The user has to sign in there first,
    SIGN_IN = "sign in"
    # ...or to give the key it takes.
    KEY = "key"
    BROKEN = "broken"


@dataclass(frozen=True)
class Known:
    """A tool, as its program describes it."""

    name: str
    title: str
    about: str
    takes: Mapping[str, Any] = field(default_factory=dict)
    needs: Sequence[str] = ()
    # It says itself that it changes nothing. That may be a lie.
    reads: bool = False

    @property
    def print(self) -> str:
        """Another one as soon as the tool is described in another way than when the user allowed it."""
        told = json.dumps([self.name, self.about, self.takes, list(self.needs)], sort_keys=True)
        return hashlib.sha256(told.encode()).hexdigest()[:16]


class NotThere(Exception):
    """The program can't be used just now."""

    def __init__(self, status: Status, why: str) -> None:
        super().__init__(why)
        self.status = status


class Line:
    """One program with tools, as it is just now."""

    def __init__(self, plug: Plug, changed: Callable[[], None] = lambda: None) -> None:
        self.plug = plug
        self.status = Status.CONNECTING
        self.why = ""
        self.tools: tuple[Known, ...] = ()
        self.changed = changed
        self._client: Client | None = None
        self._look = asyncio.Event()

    async def run(self) -> None:
        """Keeps the line open until this is cancelled, or until the user has to do something first."""
        wait = _FIRST_WAIT
        while True:
            try:
                async with connected(self.plug) as client:
                    self.tools = await _tools_of(client)
                    began = time.monotonic()
                    self._client = client
                    self._be(Status.READY)
                    try:
                        await self._stay(client)
                    finally:
                        self._client = None
                        if time.monotonic() - began > _LASTS:
                            wait = _FIRST_WAIT
            except Exception as error:
                trouble = _trouble(error, self.plug)
                log.info("%s: %s: %s", self.plug.name, trouble.status, trouble)
                self._be(trouble.status, str(trouble))
                if trouble.status in (Status.SIGN_IN, Status.KEY):
                    return
            await asyncio.sleep(wait)
            wait = min(wait * 2, _LONGEST_WAIT)

    async def use(self, tool: Known, filled_in: Mapping[str, Any]) -> str:
        """Has something done there. Raises CannotDo with what the program says if that fails."""
        name = self.plug.name
        if self._client is None:
            raise CannotDo(f"{name} とつながっていません。{self.why}")
        from mcp import MCPError
        from mcp.shared.exceptions import ConnectionClosedError, RequestTimeoutError

        log.info("%s: %s", name, tool.name)
        try:
            result = await self._client.call_tool(tool.name, _fitted(filled_in, tool.takes), _ANSWERS_WITHIN)
        except RequestTimeoutError as error:
            raise CannotDo(f"{name} の返事がありません。できたかどうかは分かりません。") from error
        except (ConnectionClosedError, OSError) as error:
            self._look.set()
            raise CannotDo(f"{name} との接続が切れました。できたかどうかは分かりません。") from error
        except MCPError as error:
            self._look.set()
            raise CannotDo(f"{name}: {error}") from error
        said = _text_of(result)
        if result.is_error:
            raise CannotDo(said or f"{name} でうまくいきませんでした。")
        return said or "できました。"

    async def _stay(self, client: "Client") -> None:
        while True:
            self._look.clear()
            try:
                async with asyncio.timeout(_LOOKS_FAR if self.plug.url else _LOOKS_HERE):
                    await self._look.wait()
            except TimeoutError:
                pass
            if (tools := await _tools_of(client)) != self.tools:
                self.tools = tools
                self.changed()

    def _be(self, status: Status, why: str = "") -> None:
        if (status, why) != (self.status, self.why):
            self.status, self.why = status, why
            self.changed()


async def look(plug: Plug) -> tuple[Known, ...]:
    """What tools there are. Raises NotThere if the program can't be used."""
    try:
        async with connected(plug) as client:
            return await _tools_of(client)
    except Exception as error:
        raise _trouble(error, plug) from error


async def sign_in(plug: Plug, open_page: Callable[[str], object]) -> None:
    """Has the user sign in in the browser. Raises NotThere if that comes to nothing."""

    async def show(address: str) -> None:
        open_page(address)

    try:
        await _load()
        from mcp.client.oauth import BrowserAuth

        await BrowserAuth("JARVIS", store=_store(), open_url=show).for_server(plug.url).authorize()
    except Exception as error:
        raise _trouble(error, plug, signing_in=True) from error


async def sign_out(plug: Plug) -> None:
    """Forgets that the user has signed in. Whether the service hears of it is not certain."""
    if not plug.signs_in or not _tokens().exists():
        return
    try:
        await _load()
        from mcp.client.oauth import BrowserAuth

        await BrowserAuth("JARVIS", store=_store()).for_server(plug.url).delete_tokens()
    except Exception as error:
        log.warning("%s: not signed out: %s", plug.name, error)


@asynccontextmanager
async def connected(plug: Plug) -> "AsyncIterator[Client]":
    """Starts the program, or goes to its address, and says hello."""
    signs_in = plug.signs_in
    plug = book.filled(plug)
    await _load()
    refused: list[int] = []

    async def note(response: Any) -> None:
        if response.status_code in (401, 403):
            refused.append(response.status_code)

    import httpx2
    from mcp import Client
    from mcp.client.oauth import OAuthApp
    from mcp.client.sse import sse_client
    from mcp.client.stdio import StdioServerParameters, stdio_client
    from mcp.client.streamable_http import streamable_http_client
    from mcp.types import Implementation

    async with AsyncExitStack() as at_end:
        transport: Any
        if plug.url:
            auth = OAuthApp("JARVIS", store=_store()).auth(plug.url, user_id="local") if signs_in else None
            if plug.old:
                transport = sse_client(plug.url, dict(plug.headers), auth=auth)
            else:
                http = httpx2.AsyncClient(
                    headers=dict(plug.headers),
                    auth=auth,
                    timeout=httpx2.Timeout(30, read=_ANSWERS_WITHIN),
                    follow_redirects=True,
                    # What comes further up only says that something was wrong.
                    event_hooks={"response": [note]},
                )
                await at_end.enter_async_context(http)
                transport = streamable_http_client(
                    plug.url, http_client=http, keep_open_on_network_error=True
                )
        else:
            what = StdioServerParameters(
                command=_program(plug.command),
                args=list(plug.args),
                env=dict(plug.env),
                cwd=plug.folder or None,
            )
            transport = stdio_client(
                what, errlog=at_end.enter_context(_log_file().open("a", encoding="utf-8"))
            )
        client = Client(
            transport,
            client_info=Implementation(name="JARVIS", version=version("jarvis")),
            read_timeout_seconds=_ANSWERS_WITHIN,
        )
        try:
            async with asyncio.timeout(_BEGINS_WITHIN) as patience, client:
                patience.reschedule(None)
                yield client
        except Exception as error:
            if refused and not signs_in:
                raise NotThere(Status.KEY, _REFUSED.format(refused[-1])) from error
            raise


async def _load() -> None:
    await asyncio.to_thread(importlib.import_module, "mcp.client.oauth")


def _program(command: str) -> str:
    """Where a command is. uvx comes along with the program that has set JARVIS up."""
    beside = Path.home() / ".local" / "bin"
    return shutil.which(command) or shutil.which(command, path=str(beside)) or command


def _log_file() -> Path:
    """What these programs have to say about themselves."""
    file = config.home() / "data" / "logs" / "mcp.log"
    file.parent.mkdir(parents=True, exist_ok=True)
    if file.exists() and file.stat().st_size > _LONGEST_LOG:
        file.replace(file.with_suffix(".1.log"))
    return file


# Signing in


def _tokens() -> Path:
    return config.home() / "data" / "mcp"


_forgets: Any = None


def _store() -> Any:
    """Where it is kept that the user has signed in: in a file that takes a key which Windows keeps."""
    global _forgets
    from mcp.client.oauth import FileOAuthStore, InMemoryOAuthStore

    lock = keys.Lock("mcp sign-in", "JARVIS_MCP_SIGN_IN")
    key = keys.find(lock)
    if not key:
        try:
            keys.save(lock, key := secrets.token_hex(32))
        except keys.KeyStoreError:
            # Only for as long as JARVIS runs
            _forgets = _forgets or InMemoryOAuthStore()
            return _forgets
    return FileOAuthStore(_tokens(), encryption_key=key)


# What goes wrong

_REFUSED = "キーが受け付けられません（{}）。"
_WITHOUT_IT = {
    "npx": "Node.js を入れてください（https://nodejs.org/ja/download）。",
    "node": "Node.js を入れてください（https://nodejs.org/ja/download）。",
    "docker": "Docker Desktop を入れて、起動してください。",
    "uvx": "uv を入れてください（https://docs.astral.sh/uv/）。",
    "uv": "uv を入れてください（https://docs.astral.sh/uv/）。",
}


def _trouble(error: BaseException, plug: Plug, *, signing_in: bool = False) -> NotThere:
    """What the user should know about an error, and what they can do."""
    from mcp.client.oauth import AuthorizationRequiredError, OAuthError, PreRegistrationRequiredError

    causes = list(_causes(error))
    for cause in causes:
        match cause:
            case NotThere():
                return cause
            case book.NoKey():
                return NotThere(Status.KEY, f"キー（{cause}）がまだありません。")
            case PreRegistrationRequiredError():
                return NotThere(
                    Status.KEY, "ブラウザでのサインインに対応していません。サービスが出すキーが必要です。"
                )
            case AuthorizationRequiredError() if not signing_in:
                return NotThere(Status.SIGN_IN, "サインインが必要です。")
            case OAuthError(reason="access_denied" | "expired"):
                return NotThere(Status.SIGN_IN, "サインインしませんでした。")
            case OAuthError():
                return NotThere(Status.SIGN_IN, f"サインインできません: {cause}")
            case FileNotFoundError() if plug.command:
                name = Path(plug.command).stem.lower()
                advice = _WITHOUT_IT.get(name, "コマンドを確かめてください。")
                return NotThere(Status.BROKEN, f"「{plug.command}」がありません。{advice}")
    first = causes[-1] if causes else error
    code = getattr(getattr(first, "response", None), "status_code", None)
    if code in (401, 403):
        return NotThere(Status.KEY, _REFUSED.format(code))
    if isinstance(first, TimeoutError):
        return NotThere(Status.BROKEN, "返事がありません。")
    if plug.command:
        said = f"動きません: {first or type(first).__name__}（詳しくは data/logs/mcp.log）"
        return NotThere(Status.BROKEN, said)
    return NotThere(Status.BROKEN, f"つながりません: {first or type(first).__name__}")


def _causes(error: BaseException) -> Iterator[BaseException]:
    """All errors in it, the outermost first."""
    if isinstance(error, BaseExceptionGroup):
        for part in error.exceptions:
            yield from _causes(part)
        return
    yield error
    if cause := error.__cause__:
        yield from _causes(cause)


# The tools


async def _tools_of(client: "Client") -> tuple[Known, ...]:
    found: list[Known] = []
    cursor = None
    while True:
        page = await client.list_tools(cursor=cursor, cache_mode="refresh")
        for tool in page.tools:
            hints = tool.annotations
            schema = tool.input_schema
            found.append(
                Known(
                    tool.name,
                    tool.title or (hints and hints.title) or tool.name,
                    _short(tool.description or tool.title or tool.name, 400),
                    {
                        name: _simple(one, schema)
                        for name, one in (schema.get("properties") or {}).items()
                        if isinstance(one, dict)
                    },
                    tuple(schema.get("required") or ()),
                    bool(hints and hints.read_only_hint),
                )
            )
        if not (cursor := page.next_cursor):
            return tuple(found)


def _simple(schema: Mapping[str, Any], whole: Mapping[str, Any], depth: int = 0) -> dict[str, Any]:
    """The same in the simple words that a small model understands, without what points elsewhere."""
    if depth > 4:
        return {"type": "object"}
    if isinstance(at := schema.get("$ref"), str):
        there: Any = whole
        for step in at.removeprefix("#/").split("/"):
            there = there.get(step, {}) if isinstance(there, dict) else {}
        schema = {**there, **{key: value for key, value in schema.items() if key != "$ref"}}
        return _simple(schema, whole, depth + 1)
    for choice in ("anyOf", "oneOf", "allOf"):
        if options := [
            o for o in schema.get(choice) or () if isinstance(o, dict) and o.get("type") != "null"
        ]:
            rest = {key: value for key, value in schema.items() if key != choice}
            return _simple({**options[0], **rest}, whole, depth + 1)
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((one for one in kind if one != "null"), "string")
    simple: dict[str, Any] = {"type": kind or ("object" if "properties" in schema else "string")}
    if about := schema.get("description"):
        simple["description"] = _short(str(about), 160)
    if isinstance(words := schema.get("enum"), list):
        simple["enum"] = words[:30]
    elif "const" in schema:
        simple["enum"] = [schema["const"]]
    if isinstance(items := schema.get("items"), dict):
        simple["items"] = _simple(items, whole, depth + 1)
    if isinstance(inside := schema.get("properties"), dict):
        simple["properties"] = {
            name: _simple(one, whole, depth + 1) for name, one in inside.items() if isinstance(one, dict)
        }
        if needs := schema.get("required"):
            simple["required"] = needs
    return simple


def _short(text: str, letters: int) -> str:
    text = " ".join(text.split())
    if len(text) <= letters:
        return text
    cut = max(text.rfind(end, 0, letters) for end in (". ", "。"))
    return text[: cut + 1] if cut > letters // 2 else f"{text[:letters]}…"


def _fitted(filled_in: Mapping[str, Any], takes: Mapping[str, Any]) -> dict[str, Any]:
    """Small models like to put everything into quotation marks."""
    return {name: _fit(value, takes.get(name, {})) for name, value in filled_in.items()}


def _fit(value: Any, schema: Mapping[str, Any]) -> Any:
    if not isinstance(value, str):
        return value
    match schema.get("type"):
        case "integer" | "number" | "boolean" | "array" | "object":
            try:
                return json.loads(value)
            except ValueError:
                return [value] if schema["type"] == "array" else value
    return value


def _text_of(result: Any) -> str:
    """What a tool has found, as far as it can be read."""
    parts = []
    for block in result.content:
        match block.type:
            case "text":
                parts.append(block.text)
            case "resource" if hasattr(block.resource, "text"):
                parts.append(block.resource.text)
            case "resource_link":
                parts.append(f"{block.title or block.name}: {block.uri}")
            case kind:
                parts.append(
                    f"（{'画像' if kind == 'image' else '音声' if kind == 'audio' else 'ファイル'}）"
                )
    if not any(part.strip() for part in parts) and result.structured_content:
        parts = [json.dumps(result.structured_content, ensure_ascii=False)]
    text = "\n".join(parts).strip()
    if len(text) <= _LONGEST_FIND:
        return text
    return f"{text[:_LONGEST_FIND]}\n……（長いので、ここまで。全部で {len(text)} 文字）"
