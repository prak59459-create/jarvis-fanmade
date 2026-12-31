"""mcp.json: which programs of others JARVIS may use, written down as other AI apps do it.

What only JARVIS knows stands beside that: `allow` (which tools take a yes),
`words` (what the user calls it) and `known` (how the tools were when the user
allowed them). A key is never written there: it goes to where Windows keeps
passwords, and `${NAME}` stands in its place.
"""

import json
import logging
import re
import shlex
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import urlsplit

from .. import config, keys
from ..core.hands import Leave

log = logging.getLogger(__name__)


class BookError(Exception):
    """mcp.json can't be used, or what was given is not understood; the message says why, for the user."""


class NoKey(Exception):
    """There is no key for one of its places. The message is the name of that place."""


@dataclass(frozen=True)
class Plug:
    """One program with tools: on the internet at an address, or on this computer by a command."""

    name: str
    url: str = ""
    headers: Mapping[str, str] = field(default_factory=dict)
    command: str = ""
    args: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    folder: str = ""
    # An address of the kind that was usual until 2025
    old: bool = False
    on: bool = True
    # What the user says when they mean it
    words: tuple[str, ...] = ()
    allow: Mapping[str, Leave] = field(default_factory=dict)
    known: Mapping[str, str] = field(default_factory=dict)

    @property
    def where(self) -> str:
        """What the user should have seen before it is used for the first time."""
        return self.url or shlex.join((self.command, *self.args))

    @property
    def places(self) -> list[str]:
        """The keys it takes, by name."""
        texts = (self.url, *self.args, *self.headers.values(), *self.env.values())
        return list(dict.fromkeys(name for text in texts for name in _PLACE.findall(text)))

    @property
    def signs_in(self) -> bool:
        """Whether the user may have to sign in there. Whoever has a key does not."""
        return bool(self.url) and not self.places and "authorization" not in map(str.lower, self.headers)

    def leave(self, tool: str, print_: str) -> Leave:
        """Whether a tool may be used just like that. `print_`: how it is now, see `line.Known`."""
        leave = self.allow.get(tool, self.allow.get(ANY, Leave.ASK))
        if leave is Leave.GIVEN and (tool not in self.allow or self.known.get(tool, print_) != print_):
            # It is not what the user has allowed any more.
            return Leave.ASK
        return leave


# In `allow`: whatever is not named
ANY = "*"

_FILE = "mcp.json"
_PLACE = re.compile(r"\$\{(\w+)\}")
_NAME = re.compile(r"[^\s/\\\"'<>|:*?${}]{1,40}")

# What other programs write that JARVIS has a use for
_THEIRS = ("type", "url", "serverUrl", "httpUrl", "headers", "command", "args", "env", "cwd", "disabled")
_OURS = ("words", "allow", "known")


def read() -> dict[str, Plug]:
    """All of them, by name. Raises BookError if the file makes no sense."""
    return {name: _plug(name, about) for name, about in _servers(_content()).items()}


def write(plug: Plug) -> None:
    """Writes one down, new or changed. What JARVIS does not know about it stays as it is."""
    content = _content()
    servers = _servers(content)
    before = servers.get(plug.name, {})
    kept = {key: value for key, value in before.items() if key not in (*_THEIRS, *_OURS)}
    servers[plug.name] = kept | _written(plug)
    _save({**content, "mcpServers": servers})


def remove(name: str) -> None:
    """Forgets one, and its keys."""
    content = _content()
    servers = _servers(content)
    if about := servers.pop(name, None):
        for place in _plug(name, about).places:
            keys.forget(lock(name, place))
        _save({**content, "mcpServers": servers})


def decide(plug: Plug, leaves: Mapping[str, Leave], prints: Mapping[str, str]) -> Plug:
    """The same after the user has said what some of its tools may do. `prints`: how they all are now."""
    allow = {**plug.allow, **leaves}
    known = {**plug.known, **{tool: prints[tool] for tool in leaves if tool in prints}}
    return replace(
        plug,
        allow=allow,
        # It is only what was allowed that must not become something else.
        known={tool: known[tool] for tool, leave in allow.items() if leave is Leave.GIVEN and tool in known},
    )


def lock(name: str, place: str) -> keys.Lock:
    """What a key is kept under. One in the environment comes first, but only if it is there for this very
    purpose: whoever wrote the instructions must not get to read any other."""
    return keys.Lock(f"mcp {name} {place}", re.sub(r"\W", "_", f"JARVIS_MCP_{name}_{place}").upper())


def filled(plug: Plug) -> Plug:
    """The same with its keys in place. Raises NoKey if one is missing."""

    def fill(text: str) -> str:
        return _PLACE.sub(lambda place: _key(plug.name, place[1]), text)

    return replace(
        plug,
        url=fill(plug.url),
        args=tuple(map(fill, plug.args)),
        headers={name: fill(value) for name, value in plug.headers.items()},
        env={name: fill(value) for name, value in plug.env.items()},
    )


def missing(plug: Plug) -> list[str]:
    """The places for which there is no key yet."""
    return [place for place in plug.places if not keys.find(lock(plug.name, place))]


def _key(name: str, place: str) -> str:
    if key := keys.find(lock(name, place)):
        return key
    raise NoKey(place)


# The file


def _content() -> dict[str, Any]:
    file = config.home() / _FILE
    if not file.exists():
        return {}
    try:
        content = json.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise BookError(f"{_FILE} を読めません: {error}") from error
    if not isinstance(content, dict):
        raise BookError(f"{_FILE} を読めません。{{ }} で囲んで書いてください。")
    return content


def _servers(content: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    servers = content.get("mcpServers", {})
    if not isinstance(servers, dict) or not all(isinstance(about, dict) for about in servers.values()):
        raise BookError(f"{_FILE} の mcpServers は、名前と中身の組で書いてください。")
    return dict(servers)


def _save(content: Mapping[str, Any]) -> None:
    file = config.home() / _FILE
    unfinished = file.with_suffix(".part")
    unfinished.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    unfinished.replace(file)


def _plug(name: str, about: Mapping[str, Any]) -> Plug:
    def wrong(what: str) -> BookError:
        return BookError(f"{name} の {what} は、このままでは使えません。")

    def words_of(what: str) -> tuple[str, ...]:
        value = about.get(what, [])
        if not isinstance(value, list) or not all(isinstance(v, str | int | float) for v in value):
            raise wrong(what)
        return tuple(map(str, value))

    def table_of(what: str) -> dict[str, str]:
        value = about.get(what) or {}
        if not isinstance(value, dict) or any(isinstance(v, dict | list) for v in value.values()):
            raise wrong(what)
        return {str(k): "" if v is None else str(v) for k, v in value.items()}

    url = str(about.get("url") or about.get("serverUrl") or about.get("httpUrl") or "").strip()
    command = str(about.get("command") or "").strip()
    if bool(url) == bool(command):
        raise BookError(f"{name} には、アドレス（url）か、コマンド（command）のどちらか一つが必要です。")
    if url and not re.fullmatch(r"https?://[^/\s]+\S*", url):
        raise wrong("url")
    try:
        allow = {tool: Leave(leave) for tool, leave in table_of("allow").items()}
    except ValueError as error:
        raise BookError(f"{name} の allow に使えるのは {', '.join(Leave)} です。") from error
    return Plug(
        name,
        url,
        table_of("headers"),
        command,
        words_of("args"),
        table_of("env"),
        str(about.get("cwd") or ""),
        about.get("type") == "sse" or url.partition("?")[0].endswith("/sse"),
        not about.get("disabled", False),
        words_of("words"),
        allow,
        table_of("known"),
    )


def _written(plug: Plug) -> dict[str, Any]:
    about: dict[str, Any] = {
        "type": "sse" if plug.old else "",
        "url": plug.url,
        "headers": dict(plug.headers),
        "command": plug.command,
        "args": list(plug.args),
        "env": dict(plug.env),
        "cwd": plug.folder,
        "disabled": not plug.on,
        "words": list(plug.words),
        "allow": {tool: leave.value for tool, leave in plug.allow.items()},
        "known": dict(plug.known),
    }
    return {what: value for what, value in about.items() if value}


# What the user pastes: the address, the command, or the JSON from the instructions


def understand(text: str) -> list[Plug]:
    """The programs in a text, as they are described for any AI app. Raises BookError if there are none."""
    text = text.strip().strip("`").strip()
    if not text:
        raise BookError("アドレスか、コマンドか、説明書にある設定（JSON）を貼り付けてください。")
    if re.match(r"https?://\S+$", text):
        return [_plug(_short(urlsplit(text).hostname or ""), {"url": text})]
    if re.match(r'\{|"[^"]*"\s*:', text):
        # Whoever wrote the instructions does not decide what takes a yes.
        return [replace(plug, on=True, words=(), allow={}, known={}) for plug in _from_json(text)]
    if "\n" in text or not re.match(r"[\"'\x21-\x7e]+(\s|$)", text):
        raise BookError(
            "何を貼り付けたのか分かりません。アドレスか、コマンドか、JSON だけを貼り付けてください。"
        )
    command, *args = (_bare(word) for word in _WORD.findall(text))
    return [Plug(_name_of(command, args), command=command, args=tuple(args))]


# A Windows path has backslashes that mean nothing special.
_WORD = re.compile(r"(?:\"[^\"]*\"|'[^']*'|[^\s\"'])+")


def _bare(word: str) -> str:
    return re.sub(r"\"([^\"]*)\"|'([^']*)'", lambda quoted: quoted[1] or quoted[2] or "", word)


def _from_json(text: str) -> list[Plug]:
    text = re.sub(r",(\s*[}\]])", r"\1", text)
    try:
        # Some instructions only show the part that belongs between the braces.
        content = json.loads(text if text.startswith("{") else f"{{{text.rstrip(',')}}}")
    except ValueError as error:
        raise BookError(f"JSON として読めません: {error}") from error
    if not isinstance(content, dict):
        raise BookError("JSON の中に、道具の設定が見つかりません。")
    if isinstance(content.get("mcp"), dict):
        content = content["mcp"]
    for around in ("mcpServers", "servers"):
        if isinstance(content.get(around), dict):
            content = content[around]
    if any(isinstance(content.get(what), str) for what in ("command", "url", "serverUrl", "httpUrl")):
        plug = _plug("?", content)
        host = urlsplit(plug.url).hostname or ""
        return [replace(plug, name=_short(host) if host else _name_of(plug.command, plug.args))]
    found = [_plug(_tidy(name), about) for name, about in content.items() if isinstance(about, dict)]
    if not found:
        raise BookError("JSON の中に、道具の設定が見つかりません。")
    return found


def _name_of(command: str, args: Sequence[str]) -> str:
    """「npx -y @modelcontextprotocol/server-memory」 is memory."""
    words = [word for word in args if not re.match(r"-|/\w$", word) and word not in _DOES_THE_REST]
    if _short(command) == "docker":
        # The options before the image have values of their own.
        words.reverse()
    telling = words[0] if words and _short(command) in _RUNS_OTHERS else command
    return _short(re.sub(r"(?<=.)[@:][\w.^~-]+$", "", telling).replace("\\", "/").rsplit("/", 1)[-1])


_DOES_THE_REST = ("run", "x", "tool", "exec", "dlx", "npx")
_RUNS_OTHERS = (
    "npx",
    "uvx",
    "uv",
    "node",
    "python",
    "python3",
    "py",
    "bunx",
    "bun",
    "deno",
    "pnpm",
    "docker",
    "cmd",
)


def _short(name: str) -> str:
    """「mcp.notion.com」 is notion, and 「mcp-server-time」 is time."""
    name = re.sub(r"\.(exe|cmd|bat|py|m?js|ts)$", "", name.lower())
    if re.fullmatch(r"[\d.]+|localhost", name):
        return "mcp"
    parts = [part for part in re.split(r"[-_.]", name) if part]
    telling = [part for part in parts if part not in _SAYS_NOTHING]
    if "." in name and telling:
        return _tidy(telling[-1])
    return _tidy("-".join(telling)) or "mcp"


_SAYS_NOTHING = frozenset(
    [
        "mcp",
        "server",
        "api",
        "www",
        "com",
        "net",
        "org",
        "io",
        "ai",
        "dev",
        "app",
        "co",
        "jp",
        "me",
        "so",
        "sh",
        "cloud",
        "remote",
        "modelcontextprotocol",
    ]
)


def _tidy(name: str) -> str:
    return re.sub(r"[\s/\\\"'<>|:*?${}]+", "-", unicodedata.normalize("NFKC", name)).strip("-")[:40]


def check_name(name: str) -> str:
    """The name as it will be written down. Raises BookError if it can't be one."""
    name = _tidy(name.strip())
    if not _NAME.fullmatch(name):
        raise BookError("名前を付けてください。")
    if name in read():
        raise BookError(f"「{name}」はもうあります。別の名前にしてください。")
    return name


# Keys

_SECRET = re.compile(r"key|token|secret|pass|pwd|auth|credential|cookie|bearer|\bpat\b|_pat$", re.I)
# The instructions show where the key belongs.
_STANDS_FOR_IT = re.compile(
    r"^<.*>$|^\$|^\[.*\]$|your|xxx|\.\.\.|…|\bhere\b|^(bearer|token|basic)?\s*$|^\*+$", re.I
)


def put_keys_away(plug: Plug) -> tuple[Plug, dict[str, str]]:
    """The same without the keys, and the keys by the name of the place each one had.

    An empty one is still to be asked for.
    """
    found: dict[str, str] = {}

    def away(called: str, value: str) -> str:
        """Takes a key out of the value of something."""
        if _PLACE.search(value):
            return value
        scheme, key = found_scheme.groups() if (found_scheme := _SCHEME.fullmatch(value)) else ("", value)
        place = re.sub(r"\W", "_", called).upper().strip("_")
        found[place] = "" if _STANDS_FOR_IT.search(key) else key
        return f"{scheme}${{{place}}}"

    def argument(at: int) -> str:
        word, before = plug.args[at], plug.args[at - 1] if at else ""
        if inside := re.fullmatch(r"(--?[\w-]+)=(.+)", word):
            return f"{inside[1]}={away(inside[1], inside[2])}" if _SECRET.search(inside[1]) else word
        if before in ("-e", "--env") and (inside := re.fullmatch(r"(\w+)=(.*)", word)):
            return f"{inside[1]}={away(inside[1], inside[2])}" if _SECRET.search(inside[1]) else word
        if before.startswith("-") and _SECRET.search(before) and not word.startswith("-"):
            return away(before, word)
        return word

    url = re.sub(
        r"(?<=[?&])([\w-]+)=([^&#]*)",
        lambda one: f"{one[1]}={away(one[1], one[2])}" if _SECRET.search(one[1]) else one[0],
        plug.url,
    )
    bare = replace(
        plug,
        url=url,
        args=tuple(argument(at) for at in range(len(plug.args))),
        headers={
            name: away(
                name if _SECRET.search(name) and name.lower() != "authorization" else f"{plug.name}_{name}",
                value,
            )
            if _SECRET.search(name)
            else value
            for name, value in plug.headers.items()
        },
        env={name: away(name, value) if _SECRET.search(name) else value for name, value in plug.env.items()},
    )
    return bare, found


_SCHEME = re.compile(r"((?:Bearer|Token|Basic|Key)\s+)(.*)", re.I | re.S)


def add(plug: Plug, found: Mapping[str, str]) -> None:
    """Writes a new one down, and puts its keys where Windows keeps them."""
    for place, key in found.items():
        if key:
            keys.save(lock(plug.name, place), key)
    write(plug)
