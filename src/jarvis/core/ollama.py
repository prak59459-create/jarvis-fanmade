"""Talks to Ollama, which runs all the models: the small ones on the CPU, the expert on the GPU."""

import json
import re
from collections.abc import AsyncGenerator, Callable, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from .hands import Tool
from .model import Call, Message, ModelError, ModelMissing, ModelUnreachable, TooLong

# What it says about a question that does not fit in differs from model to model.
_TOO_LONG = re.compile(r"exceed\w* .*\bcontext\b", re.I)
# What it says if the process of the model has ended, or can't go on.
_BROKE_OFF = re.compile(
    r"running the model|runner has .*stopped|(process|server) (has terminated|no longer|not responding)|\bEOF\b",
    re.I,
)


@dataclass(frozen=True)
class Stats:
    """What Ollama measured about one answer."""

    prompt_tokens: int
    cached_tokens: int
    answer_tokens: int
    tokens_per_second: float
    load_seconds: float


@dataclass(frozen=True)
class Resident:
    """A model that is in memory right now, in bytes."""

    name: str
    size: int
    size_vram: int

    @property
    def on_gpu(self) -> float:
        """How much of it is on the GPU, from 0 to 1."""
        return self.size_vram / self.size if self.size else 0.0

    @property
    def fits(self) -> bool:
        """Whether nearly all of it is on the GPU. The rest works on the CPU, and that makes it slow."""
        return self.on_gpu >= 0.9


def client(url: str) -> httpx.AsyncClient:
    """A client for a server on this computer.

    Proxies from the environment are for the internet, so they are left out.
    How long an answer may take is up to the caller; only connecting has a limit.
    """
    return httpx.AsyncClient(base_url=url, trust_env=False, timeout=httpx.Timeout(None, connect=2.0))


async def installed(http: httpx.AsyncClient) -> list[str]:
    """The names of all the models that this Ollama has."""
    try:
        answer = await http.get("/api/tags", timeout=5)
        answer.raise_for_status()
        return [str(model["name"]) for model in answer.json()["models"]]
    except (httpx.HTTPError, ValueError, KeyError) as error:
        raise ModelUnreachable(f"{type(error).__name__}: {error}") from error


# These could think, but take hundreds of words for every sum, most of them about how to put the answer.
_LONG_THINKERS = ("gemma4",)
# With tools at hand there is something to get right, and nothing to be original about.
_SOBER = 0.2


class OllamaModel:
    """One model with fixed options.

    The options stay the same for every request on purpose: Ollama loads the
    model again whenever they change.
    """

    def __init__(self, http: httpx.AsyncClient, name: str, options: dict[str, Any], keep_alive: str) -> None:
        self.name = name
        self.http = http
        self.stats: Stats | None = None
        self.cut_short = False
        self.calls: list[Call] = []
        # Not known before the first look.
        self._thinks: bool | None = None
        self._options = options
        self._keep_alive = keep_alive

    async def load(self) -> None:
        """Puts the model into memory; quick when it is there already, and keeps it there longer."""
        await self._post({"messages": [], "stream": False})

    async def unload(self) -> None:
        await self._post({"messages": [], "stream": False, "keep_alive": 0})

    async def installed(self) -> bool:
        try:
            answer = await self.http.post("/api/show", json={"model": self.name}, timeout=10)
        except httpx.HTTPError as error:
            raise ModelUnreachable(f"{type(error).__name__}: {error}") from error
        if answer.is_success:
            about = answer.json()
            can = "thinking" in about.get("capabilities", [])
            self._thinks = can and about.get("details", {}).get("family") not in _LONG_THINKERS
        return answer.is_success

    async def thinks(self) -> bool:
        """Whether it gets a sum right by thinking first in the way it has learned, without taking too long."""
        if self._thinks is None:
            await self.installed()
        return bool(self._thinks)

    async def pull(self, on_progress: Callable[[int, int], None]) -> None:
        """Downloads the model. What is there already is not fetched again."""
        try:
            async with self.http.stream("POST", "/api/pull", json={"model": self.name}) as answer:
                if answer.is_error:
                    raise self._refused(answer.status_code, await answer.aread())
                async for line in answer.aiter_lines():
                    part = json.loads(line) if line.strip() else {}
                    if "error" in part:
                        raise ModelError(part["error"])
                    if part.get("total"):
                        on_progress(part.get("completed", 0), part["total"])
        except httpx.HTTPError as error:
            raise ModelUnreachable(f"{type(error).__name__}: {error}") from error

    async def resident(self) -> Resident | None:
        """Where the model is in memory; None if it is not loaded."""
        try:
            answer = await self.http.get("/api/ps", timeout=5)
            answer.raise_for_status()
        except httpx.HTTPError as error:
            raise ModelUnreachable(str(error)) from error
        for model in answer.json()["models"]:
            if model["name"] == self.name or model["name"] == f"{self.name}:latest":
                return Resident(model["name"], model["size"], model.get("size_vram", 0))
        return None

    async def stream(
        self,
        messages: Sequence[Message],
        *,
        max_tokens: int,
        think: bool = False,
        tools: Sequence[Tool] = (),
        stop: Sequence[str] = (),
        on_delivered: Callable[[], None] | None = None,
    ) -> AsyncGenerator[str]:
        """The answer piece by piece. `on_delivered` is called once Ollama has the whole request.

        While the model is only thinking, the pieces are empty.
        """

        async def trace(name: str, info: dict[str, Any]) -> None:
            if name == "http11.send_request_body.complete" and on_delivered:
                on_delivered()

        options = {**self._options, "num_predict": max_tokens, "stop": list(stop)}
        asked: dict[str, Any] = {
            "messages": list(messages),
            "stream": True,
            "think": think,
            "options": options,
        }
        if tools:
            asked["tools"] = [_described(tool) for tool in tools]
            # Of all the options this one does not make Ollama load the model again.
            options["temperature"] = min(options.get("temperature", 1), _SOBER)
        body = self._body(asked)
        self.cut_short, self.calls = False, []
        try:
            async with self.http.stream(
                "POST", "/api/chat", json=body, extensions={"trace": trace}
            ) as answer:
                if answer.is_error:
                    raise self._refused(answer.status_code, await answer.aread())
                async for line in answer.aiter_lines():
                    if not line.strip():
                        continue
                    part = json.loads(line)
                    if "error" in part:
                        raise self._trouble(part["error"])
                    said = part.get("message", {})
                    self.calls += [_call(asked) for asked in said.get("tool_calls") or ()]
                    if (piece := said.get("content")) or said.get("thinking"):
                        yield piece or ""
                    if part.get("done"):
                        self.stats = _stats(part)
                        self.cut_short = part.get("done_reason") == "length"
                        return
        except httpx.HTTPError as error:
            raise ModelUnreachable(f"{type(error).__name__}: {error}") from error
        raise ModelUnreachable("the answer broke off")

    async def fill_in(self, messages: Sequence[Message], form: dict[str, Any], *, max_tokens: int) -> str:
        """An answer as JSON in the form that a schema gives."""
        options = {**self._options, "num_predict": max_tokens, "temperature": _SOBER}
        asked = {"messages": list(messages), "stream": False, "think": False, "format": form}
        answer = await self._post({**asked, "options": options})
        try:
            return str(answer.json()["message"]["content"])
        except (ValueError, KeyError, TypeError) as error:
            raise ModelError(f"{self.name}: {error}") from error

    async def embed(self, texts: Sequence[str], *, limit: float) -> list[list[float]]:
        """What each of these texts means, as a row of numbers. Only some models are made for that."""
        answer = await self._post({"input": list(texts)}, "/api/embed", limit)
        try:
            return list(answer.json()["embeddings"])
        except (ValueError, KeyError, TypeError) as error:
            raise ModelError(f"{self.name}: {error}") from error

    async def _post(
        self, extra: dict[str, Any], path: str = "/api/chat", limit: float | None = None
    ) -> httpx.Response:
        body = self._body({"options": self._options, **extra})
        try:
            answer = await self.http.post(path, json=body, timeout=httpx.Timeout(limit, connect=2.0))
        except httpx.HTTPError as error:
            raise ModelUnreachable(f"{type(error).__name__}: {error}") from error
        if answer.is_error:
            raise self._refused(answer.status_code, answer.content)
        return answer

    def _body(self, extra: dict[str, Any]) -> dict[str, Any]:
        return {"model": self.name, "keep_alive": self._keep_alive, **extra}

    def _refused(self, status: int, body: bytes) -> ModelError:
        try:
            reason = json.loads(body)["error"]
        except (ValueError, KeyError, TypeError):
            reason = body.decode(errors="replace")[:200]
        return (
            ModelMissing(f"{self.name}: {reason}") if status == 404 else self._trouble(f"{status} {reason}")
        )

    def _trouble(self, reason: str) -> ModelError:
        kind = (
            TooLong
            if _TOO_LONG.search(reason)
            else ModelUnreachable
            if _BROKE_OFF.search(reason)
            else ModelError
        )
        return kind(f"{self.name}: {reason}")


def _described(tool: Tool) -> dict[str, Any]:
    takes = {"type": "object", "properties": dict(tool.takes), "required": list(tool.needs)}
    return {
        "type": "function",
        "function": {"name": tool.name, "description": tool.about, "parameters": takes},
    }


def _call(asked: dict[str, Any]) -> Call:
    function = asked.get("function", {})
    filled_in = function.get("arguments") or {}
    return Call(str(function.get("name", "")), filled_in if isinstance(filled_in, dict) else {})


def _stats(end: dict[str, Any]) -> Stats:
    tokens, nanoseconds = end.get("eval_count", 0), end.get("eval_duration", 0)
    return Stats(
        prompt_tokens=end.get("prompt_eval_count", 0),
        cached_tokens=end.get("prompt_eval_cached_count", 0),
        answer_tokens=tokens,
        tokens_per_second=tokens / nanoseconds * 1e9 if nanoseconds else 0.0,
        load_seconds=end.get("load_duration", 0) / 1e9,
    )
