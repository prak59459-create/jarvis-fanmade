"""Who works for JARVIS: the models on this computer, and the AI services that the user has a key for."""

from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass
from typing import Any

import httpx

from . import config as settings
from . import keys
from .config import Config
from .core.cloud import PROVIDERS, Provider, internet
from .core.expert import LocalExpert
from .core.model import ModelError
from .core.ollama import OllamaModel
from .core.pool import Pool
from .core.usage import Usage
from .server import Server

# Ollama frees a model that was not used for this long. JARVIS asks for the models more often than
# that, so they stay; and in an Ollama that is not its own they are still gone soon after JARVIS is.
_KEEP = "30m"
_KEEP_FOR_NOW = "5m"


@dataclass(frozen=True)
class Models:
    """The models on this computer: two small ones on the CPU, and a big one on the GPU."""

    quick: OllamaModel
    expert: OllamaModel
    # It does not talk. It tells which texts are about the same.
    meaning: OllamaModel

    @property
    def all(self) -> list[tuple[str, OllamaModel]]:
        """Each of them and what it is for."""
        return [
            ("即答用のモデル", self.quick),
            ("本格処理用のモデル", self.expert),
            ("記憶用のモデル", self.meaning),
        ]


def models(http: httpx.AsyncClient, config: Config) -> Models:
    quick = config.quick
    on_cpu = {"num_gpu": 0, "num_thread": quick.threads}
    return Models(
        OllamaModel(http, quick.model, {**on_cpu, "num_ctx": quick.context, "temperature": 0}, _KEEP),
        expert_model(http, config, config.expert.model),
        OllamaModel(http, config.memory.model, on_cpu, _KEEP),
    )


def expert_model(http: httpx.AsyncClient, config: Config, name: str) -> OllamaModel:
    """A model that works on the GPU."""
    options = {"num_ctx": config.expert.context, "temperature": config.expert.temperature}
    return OllamaModel(http, name, options, _KEEP if config.expert.keep_loaded else _KEEP_FOR_NOW)


class OllamaKeeper:
    """Looks after the Ollama in which the expert here runs."""

    def __init__(self, server: Server, expert: Callable[[], OllamaModel]) -> None:
        self._server = server
        self._expert = expert

    @property
    def starts_it(self) -> bool:
        return self._server.command is not None

    async def back(self, within: float) -> bool:
        if not await self._server.version():
            return bool(within) and await self._server.back(within)
        # Only the model has ended. What may be left of it is not to get the next question.
        with suppress(ModelError):
            await self._expert().unload()
        return True


def services(config: Config) -> list[tuple[Provider, str | None]]:
    """The services that JARVIS may use, in the order of the user, each with its key if there is one."""
    if config.cloud.use == "off":
        return []
    return [(PROVIDERS[id], keys.find(PROVIDERS[id])) for id in config.cloud.services]


async def connect(at_end: AsyncExitStack[Any], config: Config) -> dict[Provider, httpx.AsyncClient]:
    """A connection to every service that has a key."""
    return {
        provider: await at_end.enter_async_context(internet(provider, key))
        for provider, key in services(config)
        if key
    }


def pool(
    config: Config,
    local: Models,
    connections: Mapping[Provider, httpx.AsyncClient],
    on_problem: Callable[[str], None] = lambda text: None,
) -> Pool:
    expert, cloud = config.expert, config.cloud
    return Pool(
        LocalExpert(
            local.expert,
            max_tokens=expert.max_tokens,
            timeout=expert.timeout,
            patience=expert.patience,
            context=expert.context,
        ),
        usage(config),
        connections,
        chosen={"groq": cloud.groq_model, "gemini": cloud.gemini_model, "openrouter": cloud.openrouter_model},
        max_tokens=expert.max_tokens,
        patience=cloud.timeout,
        on_problem=on_problem,
    )


def usage(config: Config) -> Usage:
    return Usage(
        settings.home() / "data" / "cloud",
        daily_requests=config.cloud.daily_requests,
        monthly_dollars=config.cloud.monthly_dollars,
    )
