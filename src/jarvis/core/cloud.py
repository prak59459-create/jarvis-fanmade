"""Talks to AI models on the internet. Groq, Gemini and OpenRouter all understand the same requests."""

import json
import logging
import re
import ssl
import time
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

from .model import Message, ModelError, ModelMissing, ModelTooSlow, ModelUnreachable

log = logging.getLogger(__name__)


class KeyRefused(ModelError):
    """The service does not accept the API key."""


class TooLong(ModelError):
    """The question, or what was found on the web for it, is more than the model can read."""


class LimitReached(ModelError):
    """No more requests for now, because there have been too many."""

    def __init__(self, reason: str, wait: float) -> None:
        super().__init__(reason)
        self.wait = wait


class NoMoney(LimitReached):
    """No more requests because they cost more than there is on the account."""


@dataclass(frozen=True)
class Provider:
    """A service that runs AI models."""

    id: str
    name: str
    # How the name is written so that it is read aloud correctly.
    spoken: str
    url: str
    key_variable: str
    key_page: str
    # What the user should know before giving JARVIS a key.
    terms: str


GROQ = Provider(
    "groq",
    "Groq",
    "グロック",
    "https://api.groq.com/openai/v1",
    "GROQ_API_KEY",
    "https://console.groq.com/keys",
    "無料プランがあり、とても速く答えます。Web で調べるときにも使います。"
    "送った内容は、不具合や不正利用の調査に必要なときを除いて、保存されません（初期設定）。",
)
GEMINI = Provider(
    "gemini",
    "Gemini",
    "ジェミニ",
    "https://generativelanguage.googleapis.com/v1beta/openai",
    "GEMINI_API_KEY",
    "https://aistudio.google.com/apikey",
    "無料枠があります（18 歳以上が対象です）。無料枠で送った内容は Google の製品の改善に使われ、"
    "人が読むこともあるので、個人的な内容や秘密は送らないでください。",
)
OPENROUTER = Provider(
    "openrouter",
    "OpenRouter",
    "オープンルーター",
    "https://openrouter.ai/api/v1",
    "OPENROUTER_API_KEY",
    "https://openrouter.ai/settings/keys",
    "いろいろな会社のモデルを使えます。JARVIS は、送った内容を集めない提供元だけを使います。",
)
PROVIDERS = {provider.id: provider for provider in (GROQ, GEMINI, OPENROUTER)}


@dataclass(frozen=True)
class WebPage:
    """Where an answer has its facts from."""

    title: str
    url: str


@dataclass
class Receipt:
    """What one request took."""

    prompt_tokens: int = 0
    answer_tokens: int = 0
    # In US dollars, if the service says so.
    cost: float = 0.0
    first_piece: float = 0.0
    pages: list[WebPage] = field(default_factory=list)


def internet(provider: Provider, key: str) -> httpx.AsyncClient:
    """A client for one service. Every answer has its own time limit, so only connecting has one here."""
    return httpx.AsyncClient(
        base_url=provider.url,
        headers={"Authorization": f"Bearer {key}"},
        timeout=httpx.Timeout(None, connect=5.0, pool=5.0),
        # The certificates that Windows trusts: virus scanners and company networks add their own.
        verify=ssl.create_default_context(),
    )


class CloudModel:
    """One model of a service, with or without the ability to look things up on the web."""

    def __init__(self, http: httpx.AsyncClient, provider: Provider, name: str) -> None:
        self.name = name
        self.provider = provider
        self.receipt = Receipt()
        self.cut_short = False
        self._http = http

    async def stream(
        self,
        messages: Sequence[Message],
        *,
        max_tokens: int,
        think: bool = False,
        search: bool = False,
        on_delivered: Callable[[], None] | None = None,
    ) -> AsyncGenerator[str]:
        """The answer piece by piece. What it took is in `receipt` afterwards."""

        asking = False

        async def trace(name: str, info: dict[str, Any]) -> None:
            nonlocal asking
            # Where there is a proxy, it gets a request of its own before.
            if name.endswith("send_request_headers.started"):
                asking = info["request"].method == b"POST"
            elif name.endswith("send_request_body.complete") and asking and on_delivered:
                on_delivered()

        self.receipt = receipt = Receipt()
        self.cut_short = False
        began = time.perf_counter()
        body = _body(self.provider, self.name, messages, max_tokens, think, search)
        marks = _SourceMarks()
        try:
            async with self._http.stream(
                "POST", "/chat/completions", json=body, extensions={"trace": trace}
            ) as answer:
                if answer.is_error:
                    raise _refused(answer, await answer.aread())
                async for part in _events(answer):
                    if "error" in part:
                        raise _failure(part["error"], 0, None)
                    _note_usage(receipt, part)
                    for choice in part.get("choices") or []:
                        delta = choice.get("delta") or {}
                        self.cut_short |= choice.get("finish_reason") == "length"
                        _note_pages(receipt, delta)
                        piece = marks.without((delta.get("content") or "").replace(_NO_SPACE, ""))
                        if piece and not receipt.first_piece:
                            receipt.first_piece = time.perf_counter() - began
                        yield piece
                if rest := marks.rest():
                    yield rest
        except httpx.HTTPError as error:
            raise ModelUnreachable(f"{self.provider.name}: {type(error).__name__}: {error}") from error


def plainly(error: ModelError) -> str:
    """What went wrong, in a few words for the user. The log has the rest."""
    match error:
        case NoMoney():
            return "料金の残高か上限が足りません"
        case LimitReached():
            return f"使える量の上限に達しました（{_in_words(error.wait)}ほどで戻ります）"
        case KeyRefused():
            return "APIキーを受け付けません"
        case ModelTooSlow():
            return "時間内に答えがありませんでした"
        case ModelUnreachable():
            return "つながりません"
    return str(error)[:80]


def _in_words(seconds: float) -> str:
    for unit, size in (("時間", 3600), ("分", 60)):
        if seconds >= 1.5 * size:
            return f"{seconds / size:.0f} {unit}"
    return f"{seconds:.0f} 秒"


async def models_of(http: httpx.AsyncClient) -> list[str]:
    """The names of all models that the key can use."""
    try:
        answer = await http.get("/models", timeout=15)
    except httpx.HTTPError as error:
        raise ModelUnreachable(f"{type(error).__name__}: {error}") from error
    if answer.is_error:
        raise _refused(answer, answer.content)
    try:
        return [str(model["id"]).removeprefix("models/") for model in answer.json()["data"]]
    except (ValueError, KeyError, TypeError) as error:
        raise ModelError(f"not a list of models: {answer.text[:80]}") from error


async def check_key(http: httpx.AsyncClient, provider: Provider) -> None:
    """Raises an error if the service does not accept the key."""
    # OpenRouter shows its models to everybody.
    path = "/key" if provider is OPENROUTER else "/models"
    try:
        answer = await http.get(path, timeout=15)
    except httpx.HTTPError as error:
        raise ModelUnreachable(f"{type(error).__name__}: {error}") from error
    if answer.is_error:
        raise _refused(answer, answer.content)


def _body(
    provider: Provider, model: str, messages: Sequence[Message], max_tokens: int, think: bool, search: bool
) -> dict[str, Any]:
    effort = "medium" if think else "low"
    body: dict[str, Any] = {
        "model": model,
        "messages": list(messages),
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    # Thoughts count as part of the answer, so they get room of their own.
    room = max_tokens + (3000 if think else 1000)
    if provider is GROQ:
        body |= {"max_completion_tokens": room}
        if "gpt-oss" in model:
            body |= {"reasoning_effort": effort, "include_reasoning": False}
        elif not think:
            body |= {"reasoning_effort": "none"}
        if search:
            body |= {"tools": [{"type": "browser_search"}], "tool_choice": "required"}
    elif provider is OPENROUTER:
        body |= {"max_tokens": room, "reasoning": {"effort": effort, "exclude": True}}
        # Only from those who don't keep what they are sent.
        body |= {"provider": {"data_collection": "deny"}}
        if search:
            body |= {"tools": [{"type": "openrouter:web_search"}]}
    else:
        body |= {"max_tokens": room, "reasoning_effort": effort}
    return body


async def _events(answer: httpx.Response) -> AsyncIterator[dict[str, Any]]:
    async for line in answer.aiter_lines():
        data = line.removeprefix("data:").strip() if line.startswith("data:") else ""
        if data == "[DONE]":
            return
        if data:
            try:
                part = json.loads(data)
            except ValueError as error:
                raise ModelError(f"not an answer: {data[:80]}") from error
            yield part


def _note_usage(receipt: Receipt, part: dict[str, Any]) -> None:
    if usage := part.get("usage"):
        receipt.prompt_tokens = usage.get("prompt_tokens") or 0
        receipt.answer_tokens = usage.get("completion_tokens") or 0
        receipt.cost = float(usage.get("cost") or 0)


_PAGE = re.compile(r"^L\d+: URL: (\S+)\s*\nL\d+: (.+)$", re.M)


def _note_pages(receipt: Receipt, delta: dict[str, Any]) -> None:
    """Collects the pages an answer is based on: Groq tells what it opened, OpenRouter what it found."""
    found = [
        WebPage(cited.get("title") or cited["url"], cited["url"])
        for note in delta.get("annotations") or []
        if (cited := note.get("url_citation"))
    ]
    for tool in delta.get("executed_tools") or []:
        if tool.get("type") == "browser.open" and (opened := _PAGE.search(tool.get("output") or "")):
            found.append(WebPage(opened[2].replace("\\", "").strip(), opened[1]))
    for page in found:
        if page.url.startswith("http") and all(page.url != known.url for known in receipt.pages):
            receipt.pages.append(page)


# Groq puts one in front of its source marks.
_NO_SPACE = "\u200b"


class _SourceMarks:
    """Takes marks like 【0†L4-L7】 out of an answer, even when they arrive in several pieces."""

    _MARK = re.compile(r"\s?【[^】]*†[^】]*】")
    _LONGEST = 60

    def __init__(self) -> None:
        self._held = ""

    def without(self, piece: str) -> str:
        text = self._MARK.sub("", self._held + piece)
        at = text.rfind("【")
        if at < 0 or "】" in text[at:] or len(text) - at > self._LONGEST:
            self._held = ""
            return text
        self._held = text[at:]
        return text[:at]

    def rest(self) -> str:
        rest, self._held = self._held, ""
        return rest


def _refused(answer: httpx.Response, body: bytes) -> ModelError:
    try:
        said = json.loads(body)
        # Gemini wraps its errors in a list.
        said = said[0] if isinstance(said, list) else said
        error = said["error"]
    except (ValueError, KeyError, IndexError, TypeError):
        error = body.decode(errors="replace")[:200]
    return _failure(error, answer.status_code, answer.headers.get("retry-after"))


_NO_SUCH_MODEL = re.compile(
    r"not a valid model|model_not_found|does not exist|decommission|no endpoints found", re.I
)
_BAD_KEY = re.compile(r"api[ _]?key", re.I)
_NO_MONEY_WAIT = 3600.0
_LIMIT_WAIT = 60.0


def _failure(error: Any, status: int, wait: str | None) -> ModelError:
    if isinstance(error, dict):
        code = error.get("code")
        status = status or (code if isinstance(code, int) else 0)
        reason = f"{code or ''} {error.get('message') or error}".strip()
    else:
        reason = str(error)
    reason = f"{status} {reason}"[:300]
    if "context_length_exceeded" in reason:
        return TooLong(reason)
    if status == 402:
        return NoMoney(reason, _NO_MONEY_WAIT)
    if status in (413, 429):
        return LimitReached(reason, _seconds(wait))
    if status == 404 or (status == 400 and _NO_SUCH_MODEL.search(reason)):
        return ModelMissing(reason)
    if status in (401, 403) or (status == 400 and _BAD_KEY.search(reason)):
        return KeyRefused(reason)
    return ModelError(reason)


def _seconds(wait: str | None) -> float:
    try:
        return max(1.0, float(wait or _LIMIT_WAIT))
    except ValueError:
        return _LIMIT_WAIT
