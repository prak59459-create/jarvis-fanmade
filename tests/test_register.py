import io
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import httpx
import pytest
from conftest import StubServer

from jarvis import keys, register
from jarvis.core.cloud import GROQ, Provider

KEY = "gsk_secret"


@pytest.fixture
def kept(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Where the keys go instead of the real place."""
    kept: dict[str, str] = {}

    def save(provider: Provider, key: str) -> None:
        kept[provider.id] = key

    monkeypatch.setattr(keys, "save", save)
    monkeypatch.setattr(keys, "find", lambda provider: kept.get(provider.id))
    monkeypatch.setattr(keys, "forget", lambda provider: kept.pop(provider.id, None) is not None)
    monkeypatch.delenv(GROQ.key_variable, raising=False)
    return kept


@pytest.fixture
def paste(monkeypatch: pytest.MonkeyPatch, stub: StubServer) -> Callable[[str], None]:
    """What the user puts in; the service is played by the stub."""

    @asynccontextmanager
    async def internet(provider: Provider, key: str) -> AsyncIterator[httpx.AsyncClient]:
        headers = {"Authorization": f"Bearer {key}"}
        async with httpx.AsyncClient(base_url=stub.url, headers=headers, trust_env=False) as client:
            yield client

    monkeypatch.setattr(register, "internet", internet)
    return lambda text: monkeypatch.setattr("sys.stdin", io.StringIO(f"{text}\n"))


async def test_a_key_that_works_is_kept_and_never_shown(
    stub: StubServer,
    kept: dict[str, str],
    paste: Callable[[str], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    stub.routes["GET /models"] = lambda query: {"data": []}
    paste(f"  {KEY} ")
    assert await register.ask_for(GROQ)
    assert kept == {"groq": KEY}
    register.show()
    said = "".join(capsys.readouterr())
    assert "登録しました" in said
    assert "groq        登録済み" in said
    assert "gemini      なし" in said
    assert KEY not in said

    assert register.forget(GROQ)
    assert kept == {}
    register.forget(GROQ)
    assert "登録されていません" in capsys.readouterr().out


@pytest.mark.parametrize("text", ["", "二重引用符", "gsk_a gsk_b", "\x16"])
async def test_what_is_no_key_is_not_even_tried(
    stub: StubServer, kept: dict[str, str], paste: Callable[[str], None], text: str
) -> None:
    paste(text)
    assert not await register.ask_for(GROQ)
    assert (kept, stub.requests) == ({}, [])


async def test_a_key_that_is_refused_is_not_kept(
    stub: StubServer,
    kept: dict[str, str],
    paste: Callable[[str], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    stub.routes["GET /models"] = lambda query: (401, {"error": {"message": "Invalid API Key"}})
    paste(KEY)
    assert not await register.ask_for(GROQ)
    assert kept == {}
    said = capsys.readouterr().out
    assert "Groq がこのキーを受け付けませんでした" in said
    assert KEY not in said
