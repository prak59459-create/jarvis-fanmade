import asyncio
import socket
from collections.abc import Mapping
from contextlib import aclosing
from typing import Any

import pytest
from conftest import StubServer

from jarvis.core.hands import Deed, Tool
from jarvis.core.model import Call, ModelError, ModelMissing, ModelUnreachable, TooLong
from jarvis.core.ollama import OllamaModel, client

OPTIONS = {"num_gpu": 0, "num_ctx": 2048}


def said(text: str) -> dict[str, Any]:
    return {"message": {"role": "assistant", "content": text}, "done": False}


END = {
    "message": {"content": ""},
    "done": True,
    "prompt_eval_count": 200,
    "prompt_eval_cached_count": 190,
    "eval_count": 30,
    "eval_duration": 500_000_000,
    "load_duration": 1_000_000,
}


async def test_stream(stub: StubServer) -> None:
    stub.routes["POST /api/chat"] = lambda request: [said("はい、"), said("391です。"), END]
    async with client(stub.url) as http:
        model = OllamaModel(http, "small", OPTIONS, "30m")
        pieces = [
            p async for p in model.stream([{"role": "user", "content": "?"}], max_tokens=24, stop=["\n"])
        ]
    assert pieces == ["はい、", "391です。"]
    assert model.stats
    assert model.stats.cached_tokens == 190
    assert model.stats.tokens_per_second == pytest.approx(60)
    _, request = stub.requests[0]
    assert request["model"] == "small"
    assert request["keep_alive"] == "30m"
    assert request["think"] is False
    assert request["options"] == {**OPTIONS, "num_predict": 24, "stop": ["\n"]}


async def test_tools(stub: StubServer) -> None:
    async def use(filled_in: Mapping[str, Any]) -> Deed | str:
        raise AssertionError("the model only asks for it")

    asks = {"function": {"name": "light", "arguments": {"on": True}}}
    broken = {"function": {"name": "light", "arguments": "on"}}
    wants = {"message": {"role": "assistant", "content": "", "tool_calls": [asks, broken]}}
    stub.routes["POST /api/chat"] = lambda request: [said("はい。"), wants, END]
    light = Tool("light", "照明をつける", use, {"on": {"type": "boolean"}}, ("on",))
    async with client(stub.url) as http:
        model = OllamaModel(http, "big", {**OPTIONS, "temperature": 0.6}, "30m")
        assert [p async for p in model.stream([], max_tokens=24, tools=[light])] == ["はい。"]
        assert model.calls == [Call("light", {"on": True}), Call("light", {})]
        assert [p async for p in model.stream([], max_tokens=24)] == ["はい。"]
    (_, first), (_, second) = stub.requests
    takes = {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]}
    about = {"name": "light", "description": "照明をつける", "parameters": takes}
    assert first["tools"] == [{"type": "function", "function": about}]
    # Nothing to be original about while there is something to get right
    assert first["options"]["temperature"] == 0.2 and second["options"]["temperature"] == 0.6
    assert "tools" not in second


async def test_delivered_is_reported_before_the_first_word(stub: StubServer) -> None:
    stub.routes["POST /api/chat"] = lambda request: [0.3, said("やっと"), END]
    order: list[str] = []
    async with client(stub.url) as http:
        model = OllamaModel(http, "big", {}, "30m")
        pieces = model.stream([], max_tokens=10, on_delivered=lambda: order.append("delivered"))
        first = asyncio.ensure_future(anext(pieces))
        await asyncio.sleep(0.15)
        assert order == ["delivered"]
        assert not first.done()
        assert await first == "やっと"
        await pieces.aclose()


async def test_who_thinks_about_sums(stub: StubServer) -> None:
    models = {
        "qwen": {"capabilities": ["completion", "thinking"], "details": {"family": "qwen35"}},
        "gemma": {"capabilities": ["completion", "thinking"], "details": {"family": "gemma4"}},
        "talker": {"capabilities": ["completion"], "details": {"family": "llama"}},
    }
    stub.routes["POST /api/show"] = lambda request: models[request["model"]]
    async with client(stub.url) as http:
        for name in models:
            model = OllamaModel(http, name, {}, "30m")
            assert [await model.thinks() for _ in range(2)] == [name == "qwen"] * 2
    # It is looked up only once.
    assert len(stub.requests) == 3


async def test_a_model_that_is_thinking_shows_only_that_it_is_alive(stub: StubServer) -> None:
    thought = {"message": {"role": "assistant", "content": "", "thinking": "えーと"}}
    stub.routes["POST /api/chat"] = lambda request: [thought, said("はい"), {"done": True}]
    async with client(stub.url) as http:
        model = OllamaModel(http, "thinker", {}, "30m")
        assert [piece async for piece in model.stream([], max_tokens=10, think=True)] == ["", "はい"]
    assert stub.requests[-1][1]["think"] is True


async def test_an_answer_that_hit_its_limit(stub: StubServer) -> None:
    ends = [{"done": True, "done_reason": reason} for reason in ("length", "stop")]
    stub.routes["POST /api/chat"] = lambda request: [said("途中"), ends.pop(0)]
    async with client(stub.url) as http:
        model = OllamaModel(http, "big", {}, "30m")
        for cut_short in (True, False):
            assert [piece async for piece in model.stream([], max_tokens=10)] == ["途中"]
            assert model.cut_short is cut_short


async def test_not_delivered_when_nobody_listens() -> None:
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{unused.getsockname()[1]}"
        delivered: list[bool] = []
        async with client(url) as http:
            model = OllamaModel(http, "big", {}, "30m")
            with pytest.raises(ModelUnreachable):
                await anext(model.stream([], max_tokens=10, on_delivered=lambda: delivered.append(True)))
            assert not delivered
            with pytest.raises(ModelUnreachable):
                await model.load()


async def test_errors(stub: StubServer) -> None:
    async with client(stub.url) as http:
        model = OllamaModel(http, "big", {}, "30m")

        stub.routes["POST /api/chat"] = lambda request: (404, {"error": 'model "big" not found'})
        with pytest.raises(ModelMissing, match="not found"):
            await anext(model.stream([], max_tokens=10))
        with pytest.raises(ModelMissing):
            await model.load()

        stub.routes["POST /api/chat"] = lambda request: (500, {"error": "not enough memory"})
        with pytest.raises(ModelError, match="not enough memory"):
            await anext(model.stream([], max_tokens=10))

        reasons = [
            "request (10829 tokens) exceeds the available context size (8192 tokens), try increasing it",
            "the input length exceeds the context length",
        ]
        stub.routes["POST /api/chat"] = lambda request: (400, {"error": reasons.pop()})
        while reasons:
            with pytest.raises(TooLong):
                await anext(model.stream([], max_tokens=10))

        stub.routes["POST /api/chat"] = lambda request: [said("途中"), {"error": "it crashed"}]
        async with aclosing(model.stream([], max_tokens=10)) as pieces:
            assert await anext(pieces) == "途中"
            with pytest.raises(ModelError, match="it crashed"):
                await anext(pieces)

        stub.routes["POST /api/chat"] = lambda request: [said("途中")]
        async with aclosing(model.stream([], max_tokens=10)) as pieces:
            assert await anext(pieces) == "途中"
            with pytest.raises(ModelUnreachable):
                await anext(pieces)


@pytest.mark.parametrize(
    ("reason", "kind"),
    [
        ("an error was encountered while running the model: unexpected EOF", ModelUnreachable),
        ("llama-server process has terminated: exit status 0xc0000409", ModelUnreachable),
        ("llama-server process no longer running: 1 ", ModelUnreachable),
        ("model runner has unexpectedly stopped, this may be due to resource limitations", ModelUnreachable),
        ("model requires more system memory (12.1 GiB) than is available (3.0 GiB)", ModelError),
        ("the request exceeds the available context size, try increasing it", TooLong),
    ],
)
async def test_whether_another_try_may_go_well(stub: StubServer, reason: str, kind: type[ModelError]) -> None:
    async with client(stub.url) as http:
        model = OllamaModel(http, "big", {}, "30m")
        for answer in ((500, {"error": reason}), [said("途中"), {"error": reason}]):
            stub.routes["POST /api/chat"] = lambda request, answer=answer: answer  # type: ignore[misc]
            with pytest.raises(ModelError) as caught:
                [piece async for piece in model.stream([], max_tokens=10)]
            assert type(caught.value) is kind


async def test_load_uses_the_same_options_as_the_answers(stub: StubServer) -> None:
    """Otherwise Ollama would load the model a second time for the first answer."""
    stub.routes["POST /api/chat"] = lambda request: {"done": True, "done_reason": "load"}
    async with client(stub.url) as http:
        model = OllamaModel(http, "small", OPTIONS, "30m")
        await model.load()
        await model.unload()
    (_, load), (_, unload) = stub.requests
    assert load["options"] == OPTIONS
    assert (load["messages"], load["keep_alive"]) == ([], "30m")
    assert unload["keep_alive"] == 0


async def test_resident_and_installed(stub: StubServer) -> None:
    stub.routes["GET /api/ps"] = lambda query: {
        "models": [{"name": "big:latest", "size": 100, "size_vram": 80}]
    }
    stub.routes["POST /api/show"] = lambda request: (
        {} if request["model"] == "big" else (404, {"error": "no"})
    )
    async with client(stub.url) as http:
        big, small = OllamaModel(http, "big", {}, "5m"), OllamaModel(http, "small", {}, "5m")
        found = await big.resident()
        assert found
        assert (found.size, found.size_vram) == (100, 80)
        assert await small.resident() is None
        assert await big.installed()
        assert not await small.installed()


async def test_pull(stub: StubServer) -> None:
    stub.routes["POST /api/pull"] = lambda request: [
        {"status": "pulling manifest"},
        {"status": "pulling abc", "digest": "abc", "total": 100},
        {"status": "pulling abc", "digest": "abc", "total": 100, "completed": 100},
        {"status": "success"},
    ]
    seen: list[tuple[int, int]] = []
    async with client(stub.url) as http:
        model = OllamaModel(http, "big", {}, "5m")
        await model.pull(lambda done, size: seen.append((done, size)))
        assert seen == [(0, 100), (100, 100)]
        stub.routes["POST /api/pull"] = lambda request: [{"error": "file does not exist"}]
        with pytest.raises(ModelError, match="does not exist"):
            await model.pull(lambda done, size: None)
