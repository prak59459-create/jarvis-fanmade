"""The AI services on the internet, played by a server on this computer."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from conftest import StubServer, events

from jarvis.core.cloud import (
    GEMINI,
    GROQ,
    OPENROUTER,
    PROVIDERS,
    CloudModel,
    KeyRefused,
    LimitReached,
    NoMoney,
    Provider,
    TooLong,
    WebPage,
    check_key,
    internet,
    models_of,
    plainly,
)
from jarvis.core.model import ModelError, ModelMissing, ModelTooSlow, ModelUnreachable

ASKED = [{"role": "user", "content": "こんにちは"}]
CHAT = "POST /chat/completions"


@pytest.fixture
async def http(stub: StubServer) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(base_url=stub.url, trust_env=False) as client:
        yield client


async def whole(model: CloudModel, **options: Any) -> str:
    return "".join([piece async for piece in model.stream(ASKED, max_tokens=100, **options)])


async def test_an_answer_and_what_it_took(stub: StubServer, http: httpx.AsyncClient) -> None:
    usage = {"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 3, "cost": 0.0005}}
    stub.routes[CHAT] = lambda request: events("はい、", 0.05, "どうぞ。", usage)
    model, delivered = CloudModel(http, GROQ, "openai/gpt-oss-120b"), []
    assert await whole(model, on_delivered=lambda: delivered.append(True)) == "はい、どうぞ。"
    assert delivered == [True]
    receipt = model.receipt
    assert (receipt.prompt_tokens, receipt.answer_tokens, receipt.cost) == (12, 3, 0.0005)
    assert 0 < receipt.first_piece < 1


async def test_the_key_goes_with_every_request() -> None:
    async with internet(GROQ, "secret") as client:
        assert client.headers["Authorization"] == "Bearer secret"
        assert str(client.base_url).startswith("https://api.groq.com/")


@pytest.mark.parametrize("provider", PROVIDERS.values(), ids=lambda p: p.id)
async def test_every_service_is_told_how_much_to_think(
    stub: StubServer, http: httpx.AsyncClient, provider: Provider
) -> None:
    stub.routes[CHAT] = lambda request: events("はい。")
    model = CloudModel(http, provider, "openai/gpt-oss-120b")
    await whole(model)
    await whole(model, think=True)
    little, much = (request for _, request in stub.requests)
    for request, effort in ((little, "low"), (much, "medium")):
        told = request.get("reasoning_effort") or request["reasoning"]["effort"]
        assert told == effort
        assert "tools" not in request
    # What is thought takes up room of the answer.
    room = [r.get("max_completion_tokens") or r["max_tokens"] for r in (little, much)]
    assert 100 < room[0] < room[1]


async def test_only_who_can_look_things_up_is_asked_to(stub: StubServer, http: httpx.AsyncClient) -> None:
    stub.routes[CHAT] = lambda request: events("晴れです。")
    await whole(CloudModel(http, GROQ, "openai/gpt-oss-120b"), search=True)
    await whole(CloudModel(http, OPENROUTER, "openrouter/free"), search=True)
    groq, openrouter = (request for _, request in stub.requests)
    assert (groq["tools"], groq["tool_choice"]) == ([{"type": "browser_search"}], "required")
    assert openrouter["tools"] == [{"type": "openrouter:web_search"}]
    assert openrouter["provider"] == {"data_collection": "deny"}


async def test_where_a_looked_up_answer_comes_from(stub: StubServer, http: httpx.AsyncClient) -> None:
    opened = "L0: \nL1: URL: https://example.com/weather\nL2: 東京の天気 \\- 例\nL3: 晴れ"
    tools = [{"type": "browser.search", "output": "…"}, {"type": "browser.open", "output": opened}]
    cited = {"url_citation": {"url": "https://example.org/news", "title": "ニュース"}}
    stub.routes[CHAT] = lambda request: events(
        {"choices": [{"delta": {"executed_tools": tools}}]},
        # The marks of the search tool may arrive in pieces. They are no part of the answer.
        *("晴れ【0†", "L3-L", "4】です。", "【速報】もどうぞ。【"),
        {"choices": [{"delta": {"annotations": [cited, cited]}}]},
    )
    model = CloudModel(http, GROQ, "openai/gpt-oss-120b")
    assert await whole(model, search=True) == "晴れです。【速報】もどうぞ。【"
    assert model.receipt.pages == [
        WebPage("東京の天気 - 例", "https://example.com/weather"),
        WebPage("ニュース", "https://example.org/news"),
    ]


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (401, {"error": {"message": "Invalid API Key", "code": "invalid_api_key"}}, KeyRefused),
        (
            400,
            [{"error": {"code": 400, "message": "API key not valid. Please pass a valid one."}}],
            KeyRefused,
        ),
        (404, {"error": {"message": "The model `x` does not exist"}}, ModelMissing),
        (400, {"error": {"message": "x is not a valid model ID", "code": 400}}, ModelMissing),
        (402, {"error": {"message": "Insufficient credits", "code": 402}}, NoMoney),
        (413, {"error": {"message": "Request too large"}}, LimitReached),
        (400, {"error": {"code": "context_length_exceeded", "message": "Please reduce …"}}, TooLong),
        (503, {"error": {"message": "high demand"}}, ModelError),
        (502, b"<html>bad gateway</html>", ModelError),
    ],
)
async def test_what_went_wrong_is_told_apart(
    stub: StubServer, http: httpx.AsyncClient, status: int, body: Any, expected: type[ModelError]
) -> None:
    stub.routes[CHAT] = lambda request: (status, body)
    with pytest.raises(ModelError) as caught:
        await whole(CloudModel(http, GEMINI, "x"))
    assert type(caught.value) is expected
    assert str(status) in str(caught.value)


def test_the_user_is_told_in_plain_words() -> None:
    assert plainly(LimitReached("429 …", 9.8)) == "使える量の上限に達しました（10 秒ほどで戻ります）"
    assert plainly(LimitReached("429 …", 432)) == "使える量の上限に達しました（7 分ほどで戻ります）"
    assert plainly(LimitReached("429 …", 7200)) == "使える量の上限に達しました（2 時間ほどで戻ります）"
    assert plainly(NoMoney("402 …", 3600)) == "料金の残高か上限が足りません"
    assert plainly(ModelUnreachable("Groq: ConnectError: …")) == "つながりません"
    assert plainly(ModelTooSlow("no answer for 20 s")) == "時間内に答えがありませんでした"
    assert plainly(ModelError("503 " + "x" * 500)) == "503 " + "x" * 76


async def test_what_is_no_answer_at_all(stub: StubServer, http: httpx.AsyncClient) -> None:
    # Like the login page of a hotel instead of the service.
    stub.routes[CHAT] = lambda request: b"data: <html>\n\n"
    stub.routes["GET /models"] = lambda query: {"hello": "world"}
    with pytest.raises(ModelError, match="not an answer: <html>"):
        await whole(CloudModel(http, GROQ, "x"))
    with pytest.raises(ModelError, match="not a list of models"):
        await models_of(http)


async def test_an_answer_that_hit_its_limit(stub: StubServer, http: httpx.AsyncClient) -> None:
    ends: list[Any] = [{"choices": [{"finish_reason": reason}]} for reason in ("length", "stop")]
    stub.routes[CHAT] = lambda request: events("途中", ends.pop(0))
    model = CloudModel(http, GROQ, "x")
    for cut_short in (True, False):
        assert await whole(model) == "途中"
        assert model.cut_short is cut_short


async def test_an_error_in_the_middle_of_an_answer(stub: StubServer, http: httpx.AsyncClient) -> None:
    stub.routes[CHAT] = lambda request: events("はい、", {"error": {"code": 429, "message": "too many"}})
    with pytest.raises(LimitReached) as caught:
        await whole(CloudModel(http, OPENROUTER, "x"))
    assert caught.value.wait == 60


async def test_whoever_stops_listening_hangs_up() -> None:
    hung_up = asyncio.Event()

    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        piece = events("これから長い話を")[0]
        writer.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
        writer.write(f"{len(piece):x}\r\n".encode() + piece + b"\r\n")
        # What comes now is the rest of the request, and then nothing but the end of the connection.
        while await reader.read(1000):
            pass
        hung_up.set()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    async with server, httpx.AsyncClient(base_url=url, trust_env=False) as http:
        listening = asyncio.create_task(whole(CloudModel(http, GROQ, "x")))
        await asyncio.sleep(0.2)
        assert not hung_up.is_set()
        listening.cancel()
        async with asyncio.timeout(2):
            await hung_up.wait()


async def test_a_service_that_is_not_there() -> None:
    async with httpx.AsyncClient(base_url="http://127.0.0.1:9", trust_env=False) as nobody:
        with pytest.raises(ModelUnreachable, match="Groq"):
            await whole(CloudModel(nobody, GROQ, "x"))
        with pytest.raises(ModelUnreachable):
            await models_of(nobody)
        with pytest.raises(ModelUnreachable):
            await check_key(nobody, GROQ)


async def test_the_list_of_models(stub: StubServer, http: httpx.AsyncClient) -> None:
    stub.routes["GET /models"] = lambda query: {"data": [{"id": "models/gemini-x"}, {"id": "a/b:free"}]}
    assert await models_of(http) == ["gemini-x", "a/b:free"]
    stub.routes["GET /models"] = lambda query: (401, {"error": {"message": "no"}})
    with pytest.raises(KeyRefused):
        await models_of(http)


async def test_a_key_is_checked_where_it_matters(stub: StubServer, http: httpx.AsyncClient) -> None:
    stub.routes |= {
        "GET /models": lambda query: {"data": []},
        "GET /key": lambda query: (401, {"error": "no"}),
    }
    await check_key(http, GROQ)
    # OpenRouter shows its models to everybody, so that would say nothing.
    with pytest.raises(KeyRefused):
        await check_key(http, OPENROUTER)
