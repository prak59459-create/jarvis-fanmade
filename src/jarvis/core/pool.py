"""The AI services that can be used, which of their models suits a job, and who is asked first."""

import asyncio
import logging
import math
import re
import time
from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from contextlib import aclosing
from dataclasses import dataclass, field

import httpx

from . import prompts
from .cloud import (
    GEMINI,
    GROQ,
    OPENROUTER,
    PROVIDERS,
    CloudModel,
    Garbled,
    KeyRefused,
    LimitReached,
    Provider,
    WebPage,
    models_of,
)
from .expert import HERE, Assignment, Expert, LocalExpert, in_time, longest
from .model import Message, ModelError, ModelMissing, TooLong
from .router import Job, Route
from .usage import Usage

log = logging.getLogger(__name__)

# Which models to take, best first. Names come and go every few months, so these are looked up in the list
# that the service gives out; if several fit, the biggest or newest is taken.
_FREE_ROUTER = "openrouter/free"
_MODELS: dict[str, tuple[str, ...]] = {
    GROQ.id: (r"openai/gpt-oss-\d+b", r"(?!.*(whisper|guard|orpheus|tts|allam))[\w.-]+/[\w.-]+"),
    GEMINI.id: (r"gemini-flash-lite-latest", r"gemini-flash-latest", r"gemini-[\d.]+-flash(-lite)?"),
    OPENROUTER.id: (re.escape(_FREE_ROUTER), r".*:free"),
}
# For these it is worth waiting longer.
_HARD = (Job.REASON, Job.CODE)
_CAN_SEARCH = {GROQ.id: r"openai/gpt-oss-\d+b", OPENROUTER.id: r".+"}
# More models of one service are not tried for the same question.
_MOST_PER_SERVICE = 2

# How long to leave a model alone that has failed.
_REST = 60.0
_SLOW = 8.0
# Whoever waits for the end of a rest is not to be there a moment too soon.
_MARGIN = 0.05


@dataclass
class _Record:
    """How a model has done so far."""

    rests_until: float = 0.0
    first_piece: float = 0.0


@dataclass
class _Service:
    provider: Provider
    http: httpx.AsyncClient
    # The model that the user wants, if any.
    chosen: str = ""
    models: list[str] = field(default_factory=list)
    key_refused: bool = False


class CloudExpert:
    """A model on the internet as somebody to ask."""

    def __init__(self, pool: "Pool", model: CloudModel, *, search: bool) -> None:
        self.model = model
        self.search = search
        self._pool = pool

    @property
    def id(self) -> str:
        return self.model.provider.id

    @property
    def name(self) -> str:
        return self.model.provider.name

    @property
    def spoken(self) -> str:
        return self.model.provider.spoken

    @property
    def pages(self) -> list[WebPage]:
        return self.model.receipt.pages

    @property
    def cut_short(self) -> bool:
        return self.model.cut_short

    async def answer(self, task: Assignment, on_delivered: Callable[[], None]) -> AsyncGenerator[str]:
        messages = prompts.for_expert_outside(
            task.turn,
            task.past,
            search=self.search,
            web=task.web,
            abilities=task.abilities,
            known=task.known,
        )

        def delivered() -> None:
            for turn in (*task.past, task.turn):
                turn.shared.add(self.id)
            on_delivered()

        async for piece in self.work_on(messages, task.job, delivered):
            yield piece

    async def work_on(
        self,
        messages: Sequence[Message],
        job: Job = Job.WRITE,
        on_delivered: Callable[[], None] = lambda: None,
    ) -> AsyncGenerator[str]:
        told = False
        try:
            async with aclosing(self._try(messages, job, on_delivered)) as pieces:
                async for piece in pieces:
                    told |= bool(piece)
                    yield piece
            return
        except Garbled:
            if told:
                raise
        async with aclosing(self._try(messages, job, on_delivered)) as pieces:
            async for piece in pieces:
                yield piece

    async def _try(
        self, messages: Sequence[Message], job: Job, on_delivered: Callable[[], None]
    ) -> AsyncGenerator[str]:
        pool, began, end = self._pool, time.perf_counter(), "stopped"
        pieces = self.model.stream(
            messages,
            max_tokens=longest(job, pool.max_tokens),
            think=job in _HARD,
            search=self.search,
            on_delivered=on_delivered,
        )
        try:
            async with aclosing(in_time(pieces, pool.patience)) as timed:
                async for piece in timed:
                    yield piece
            end = "ok"
        except ModelError as error:
            end = type(error).__name__
            pool.failed(self, error)
            raise
        finally:
            pool.used(self, job, time.perf_counter() - began, end)


class Pool:
    """Everybody who can be asked: the expert here, and models of the services that have a key."""

    def __init__(
        self,
        here: LocalExpert,
        usage: Usage,
        services: Mapping[Provider, httpx.AsyncClient],
        *,
        chosen: Mapping[str, str] | None = None,
        max_tokens: int = 1024,
        patience: float = 20.0,
        on_problem: Callable[[str], None] = lambda text: None,
    ) -> None:
        self.here = here
        self.usage = usage
        self.max_tokens = max_tokens
        self.patience = patience
        self._services = [
            _Service(provider, http, (chosen or {}).get(provider.id, ""))
            for provider, http in services.items()
        ]
        self._records: dict[str, _Record] = {}
        self._on_problem = on_problem

    @property
    def services(self) -> list[Provider]:
        """The services that have a key which works, as far as is known."""
        return [service.provider for service in self._services if not service.key_refused]

    @property
    def rest_before_search(self) -> float:
        """How many seconds it takes until somebody can look things up on the web; infinite if nobody can."""
        if not self.usage.requests_left:
            return math.inf
        times = [
            self._record(service.provider, name).rests_until
            for service in self._services
            if self._may_search(service) and not service.key_refused
            for name in self._names(service, Job.SEARCH)
            if re.fullmatch(_CAN_SEARCH[service.provider.id], name)
        ]
        rest = min(times, default=math.inf) - time.monotonic()
        return rest + _MARGIN if rest > 0 else 0.0

    def spoken(self, id: str) -> str:
        return PROVIDERS[id].spoken if id in PROVIDERS else "クラウドの AI"

    def missing(self, id: str) -> str:
        """Why this service, or with "cloud" any at all, can't be asked, and what to do; empty if it can."""
        there = {service.id for service in self.services}
        if id not in there and (id in PROVIDERS or not there):
            example = PROVIDERS.get(id, GROQ)
            return f"{example.name} を使うには、設定の「クラウド」でAPIキーを登録してください。"
        return self._used_up()

    def missing_search(self) -> str:
        """Why nobody can look things up on the web, and what to do about it; empty if it can be done."""
        if not any(self._may_search(s) and not s.key_refused for s in self._services):
            return "Web で調べられるようにするには、設定の「クラウド」で Groq のAPIキーを登録してください（無料）。"
        return self._used_up()

    def _used_up(self) -> str:
        if self.usage.requests_left:
            return ""
        return "今日クラウドの AI に送れる回数を使い切りました。上限は設定の「クラウド」で変えられます。"

    async def look_around(self) -> None:
        """Asks each service for its models. Until then, and if it fails, the usual names are used."""

        async def look(service: _Service) -> None:
            try:
                service.models = await models_of(service.http)
            except ModelError as error:
                self._note(service, None, error)
            else:
                log.info("%s has %d models", service.provider.name, len(service.models))

        await asyncio.gather(*(look(service) for service in self._services))

    def line_up(self, route: Route, first: str) -> list[Expert]:
        """Who to ask, the best first; each is only asked if those before could not answer.

        `first` is who usually starts: HERE, "cloud" or a service.
        """
        if route.ask == (HERE,):
            return [self.here]
        named = route.ask or (() if first == HERE else (first,))
        if route.job is Job.SEARCH:
            return [*self._outside(route.job, named, search=True)] or [self.here]
        outside = self._outside(route.job, named)
        if named:
            wanted = [e for e in outside if e.id in named or "cloud" in named]
            return [*wanted, self.here, *(e for e in outside if e not in wanted)]
        return [self.here, *outside]

    def everybody(self, route: Route) -> list[list[Expert]]:
        """Who can answer a question that several should answer, the best first, each side by itself.

        Nobody if it is to be looked up.
        """
        named = route.ask
        if route.job is Job.SEARCH:
            return []
        sides: dict[str, list[Expert]] = {}
        experts: list[Expert] = [self.here, *self._outside(route.job, named)]
        for expert in experts:
            if "cloud" in named or expert.id in named:
                sides.setdefault(expert.id, []).append(expert)
        return list(sides.values())

    def helpers(self, *, anybody: bool) -> list[Expert]:
        """Who can help with what is looked up, besides looking it up: whoever is here, and then those outside
        who get to read the question anyway, or `anybody`."""
        outside = self._outside(Job.WRITE)
        return [self.here, *(expert for expert in outside if anybody or expert.id in _CAN_SEARCH)]

    def _outside(self, job: Job, named: tuple[str, ...] = (), *, search: bool = False) -> list[CloudExpert]:
        if not self.usage.requests_left:
            return []
        now = time.monotonic()
        found: list[tuple[int, CloudExpert]] = []
        for service in self._services:
            if service.key_refused or (search and not self._may_search(service)):
                continue
            names = [
                name
                for name in self._names(service, job)
                if self._record(service.provider, name).rests_until <= now
                and (not search or re.fullmatch(_CAN_SEARCH[service.provider.id], name))
            ]
            found += [
                (choice, CloudExpert(self, CloudModel(service.http, service.provider, name), search=search))
                for choice, name in enumerate(names[:_MOST_PER_SERVICE])
            ]

        def place(entry: tuple[int, CloudExpert]) -> tuple[int, bool, int]:
            choice, expert = entry
            # Who was named comes first, who has lately been slow comes last, and the best of every
            # service comes before the second best of any.
            named_as = named.index(expert.id) if expert.id in named else len(named)
            slow = self._record(expert.model.provider, expert.model.name).first_piece > _SLOW
            return named_as, slow, choice

        return [expert for _, expert in sorted(found, key=place)]

    def _may_search(self, service: _Service) -> bool:
        # OpenRouter takes money for every search, even with a free model.
        return service.provider.id in _CAN_SEARCH and (service.provider is GROQ or self.usage.may_spend)

    def _affordable(self, service: _Service, model: str) -> bool:
        return (
            service.provider is not OPENROUTER or model.endswith((":free", "/free")) or self.usage.may_spend
        )

    def _names(self, service: _Service, job: Job) -> list[str]:
        """The models of a service that suit a job, best first."""
        patterns = _MODELS[service.provider.id]
        if service.provider is GEMINI and job in _HARD:
            patterns = (patterns[1], patterns[0], *patterns[2:])
        known = service.models
        if not known:
            # The list is not there yet. These names have been valid for a long time.
            known = {
                GROQ.id: ["openai/gpt-oss-120b", "openai/gpt-oss-20b"],
                GEMINI.id: ["gemini-flash-lite-latest", "gemini-flash-latest"],
                OPENROUTER.id: [_FREE_ROUTER],
            }[service.provider.id]
        names = [service.chosen] if service.chosen and self._affordable(service, service.chosen) else []
        for pattern in patterns:
            names += sorted((n for n in known if re.fullmatch(pattern, n)), key=_size, reverse=True)
        return list(dict.fromkeys(names))

    def _record(self, provider: Provider, model: str) -> _Record:
        return self._records.setdefault(f"{provider.id} {model}", _Record())

    def failed(self, expert: CloudExpert, error: ModelError) -> None:
        service = next(s for s in self._services if s.provider is expert.model.provider)
        self._note(service, expert.model.name, error)

    def used(self, expert: CloudExpert, job: Job, seconds: float, end: str) -> None:
        receipt, provider = expert.model.receipt, expert.model.provider
        record = self._record(provider, expert.model.name)
        if receipt.first_piece:
            before = record.first_piece or receipt.first_piece
            record.first_piece = (before + receipt.first_piece) / 2
        self.usage.record(provider.id, expert.model.name, job.value, receipt, seconds, end)
        log.info("%s %s for %s: %s after %.1f s", provider.id, expert.model.name, job.value, end, seconds)

    def _note(self, service: _Service, model: str | None, error: ModelError) -> None:
        """Remembers a failure, so that the next question does not run into it again."""
        provider = service.provider
        log.warning("%s %s: %s: %s", provider.name, model or "", type(error).__name__, error)
        if isinstance(error, KeyRefused):
            if not service.key_refused:
                self._on_problem(
                    f"{provider.name} がAPIキーを受け付けません。設定の「クラウド」で登録し直してください。"
                )
            service.key_refused = True
        elif model and not isinstance(error, (TooLong, Garbled)):
            rest = _REST
            if isinstance(error, LimitReached):
                rest = error.wait
            elif isinstance(error, ModelMissing):
                rest = math.inf
            self._record(provider, model).rests_until = time.monotonic() + rest


def _size(name: str) -> tuple[float, ...]:
    """The numbers in the name of a model: its version, or how big it is."""
    return tuple(float(number) for number in re.findall(r"\d+(?:\.\d+)?", name))
