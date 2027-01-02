import math
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import Cloud, StubServer, events
from test_core import Model

from jarvis.core.cloud import GEMINI, GROQ, OPENROUTER, Provider
from jarvis.core.conversation import Turn
from jarvis.core.events import Source
from jarvis.core.expert import HERE, Assignment, Expert, LocalExpert
from jarvis.core.model import ModelError, ModelTooSlow
from jarvis.core.pool import CloudExpert, Pool
from jarvis.core.router import Job, Route
from jarvis.core.usage import Usage

TALK, SEARCH = Route("空はなぜ青い", Job.TALK), Route("今日の天気", Job.SEARCH)
BIG, SMALL = "openai/gpt-oss-120b", "openai/gpt-oss-20b"

Make = Callable[..., Pool]


@pytest.fixture
def make(cloud: Cloud, tmp_path: Path) -> Make:
    def make(
        *providers: Provider, daily: int = 100, money: float = 0, patience: float = 5, **chosen: str
    ) -> Pool:
        for provider in providers:
            cloud.has_key(provider)
        return Pool(
            LocalExpert(Model(), max_tokens=100, timeout=60),
            Usage(tmp_path / "cloud", daily_requests=daily, monthly_dollars=money),
            {provider: cloud.services[provider] for provider in providers},
            chosen=chosen,
            max_tokens=100,
            patience=patience,
        )

    return make


def names(experts: list[Expert]) -> list[str]:
    return [e.model.name if isinstance(e, CloudExpert) else e.id for e in experts]


async def answer(expert: Expert, route: Route = TALK, *past: Turn) -> str:
    task = Assignment(Turn(9, route.text), route.job, past)
    return "".join([piece async for piece in expert.answer(task, lambda: None)])


def test_the_expert_here_comes_first_and_then_the_services_in_order(make: Make) -> None:
    pool = make(GEMINI, GROQ)
    # The second best of a service only comes after the best of the others.
    assert names(pool.line_up(TALK, HERE)) == [
        HERE,
        *("gemini-flash-lite-latest", BIG),
        *("gemini-flash-latest", SMALL),
    ]
    assert names(make().line_up(TALK, HERE)) == [HERE]


def test_whoever_is_named_comes_first(make: Make) -> None:
    pool = make(GEMINI, GROQ)
    asked = Route("空はなぜ青い", Job.TALK, ("groq",))
    assert [e.id for e in pool.line_up(asked, HERE)] == ["groq", "groq", HERE, "gemini", "gemini"]
    assert [e.id for e in pool.line_up(TALK, "groq")] == ["groq", "groq", HERE, "gemini", "gemini"]
    assert [e.id for e in pool.line_up(TALK, "cloud")] == ["gemini", "groq", "gemini", "groq", HERE]
    # Who asks for the model here does not want anybody else.
    assert names(pool.line_up(Route("秘密の相談", Job.TALK, (HERE,)), "groq")) == [HERE]


def test_only_groq_looks_things_up_for_free(make: Make) -> None:
    everybody = (GEMINI, OPENROUTER, GROQ)
    assert names(make(*everybody).line_up(SEARCH, HERE)) == [BIG, SMALL]
    assert names(make(*everybody, money=1).line_up(SEARCH, HERE)) == ["openrouter/free", BIG, SMALL]
    without = make(GEMINI, OPENROUTER)
    assert without.rest_before_search == math.inf
    assert "設定の「クラウド」で Groq の" in without.missing_search()
    assert names(without.line_up(SEARCH, HERE)) == [HERE]


async def test_models_are_picked_from_what_the_service_has(make: Make, stub: StubServer) -> None:
    offers = [
        "whisper-large-v4",
        "meta/llama-guard-9",
        "openai/gpt-oss-20b",
        "openai/gpt-oss-300b",
        "qwen/q3",
    ]
    stub.routes["GET /groq/models"] = lambda query: {"data": [{"id": name} for name in offers]}
    pool = make(GROQ)
    await pool.look_around()
    assert names(pool.line_up(TALK, "groq")) == ["openai/gpt-oss-300b", "openai/gpt-oss-20b", HERE]


def test_the_model_that_the_user_wants(make: Make) -> None:
    assert names(make(GROQ, groq="qwen/q3").line_up(TALK, "groq"))[:2] == ["qwen/q3", BIG]
    # What costs money is only used with a limit for it.
    paid = "some/expensive-model"
    assert paid not in names(make(OPENROUTER, openrouter=paid).line_up(TALK, "openrouter"))
    assert names(make(OPENROUTER, openrouter=paid, money=5).line_up(TALK, "openrouter"))[0] == paid


async def test_who_has_failed_is_left_alone_for_a_while(make: Make, cloud: Cloud) -> None:
    pool = make(GROQ)
    big, small = pool.line_up(SEARCH, HERE)
    cloud.answers(GROQ, (429, {"error": {"message": "slow down"}}))
    with pytest.raises(ModelError):
        await answer(big, SEARCH)
    assert names(pool.line_up(SEARCH, HERE)) == [SMALL]
    assert pool.rest_before_search == 0
    with pytest.raises(ModelError):
        await answer(small, SEARCH)
    assert 0 < pool.rest_before_search < 61
    # That is over soon, so there is nothing for the user to do.
    assert pool.missing_search() == ""


async def test_a_question_that_was_too_long_is_not_the_fault_of_the_model(make: Make, cloud: Cloud) -> None:
    pool = make(GROQ)
    cloud.answers(GROQ, events({"error": {"code": "context_length_exceeded", "message": "Please reduce …"}}))
    with pytest.raises(ModelError):
        await answer(pool.line_up(SEARCH, HERE)[0], SEARCH)
    assert names(pool.line_up(SEARCH, HERE)) == [BIG, SMALL]


async def test_a_key_that_is_refused_is_reported_once(make: Make, cloud: Cloud) -> None:
    told: list[str] = []
    pool = make(GROQ, GEMINI)
    pool._on_problem = told.append
    cloud.answers(GROQ, (401, {"error": {"message": "Invalid API Key"}}))
    for expert in pool.line_up(TALK, "groq")[:2]:
        with pytest.raises(ModelError):
            await answer(expert)
    assert len(told) == 1
    assert "設定の「クラウド」" in told[0]
    assert pool.services == [GEMINI]
    assert "Groq を使うには、設定の「クラウド」" in pool.missing("groq")
    assert pool.missing("gemini") == pool.missing("cloud") == ""


async def test_who_was_slow_is_asked_last(make: Make, cloud: Cloud) -> None:
    pool = make(GROQ, GEMINI)
    pool._record(GROQ, BIG).first_piece = 30
    assert names(pool.line_up(TALK, "cloud")) == [
        "gemini-flash-lite-latest",
        SMALL,
        "gemini-flash-latest",
        *(BIG, HERE),
    ]


async def test_silence_has_a_limit(make: Make, cloud: Cloud) -> None:
    pool = make(GROQ, patience=0.1)
    cloud.answers(GROQ, events(0.5, "やっと"))
    with pytest.raises(ModelTooSlow):
        await answer(pool.line_up(TALK, "groq")[0])


async def test_the_limit_for_a_day(make: Make, cloud: Cloud) -> None:
    pool = make(GROQ, daily=1)
    cloud.answers(GROQ, events("青い光です。"))
    assert await answer(pool.line_up(TALK, "groq")[0]) == "青い光です。"
    assert names(pool.line_up(TALK, "groq")) == [HERE]
    assert pool.rest_before_search == math.inf
    for missing in (pool.missing("groq"), pool.missing("cloud"), pool.missing_search()):
        assert "回数を使い切りました" in missing


async def test_what_was_sent_is_remembered(make: Make, cloud: Cloud) -> None:
    pool = make(GROQ)
    cloud.answers(GROQ, events("青い光です。"))
    past = Turn(1, "おはよう")
    past.finish("おはようございます。", Source.INSTANT)
    assert not past.shared
    await answer(pool.line_up(TALK, "groq")[0], TALK, past)
    assert past.shared == {"groq"}
    (request,) = cloud.asked(GROQ)
    said = [m["content"] for m in request["messages"][1:]]
    assert said == ["おはよう", "おはようございます。", "空はなぜ青い"]
    assert pool.usage.requests_today("groq") == 1


def test_one_from_each_side_for_a_question_to_everybody(make: Make) -> None:
    pool = make(GROQ, GEMINI)
    everybody = Route("空はなぜ青い", Job.TALK, ("cloud",), together=True)
    sides = pool.everybody(everybody)
    assert [{expert.id for expert in side} for side in sides] == [{HERE}, {"groq"}, {"gemini"}]
    assert names(sides[1]) == [BIG, SMALL]
    two = Route("空はなぜ青い", Job.TALK, ("gemini", "groq"), together=True)
    assert [side[0].id for side in pool.everybody(two)] == ["gemini", "groq"]
    # Those who can't look anything up would only guess.
    assert pool.everybody(Route("今日の天気", Job.SEARCH, ("cloud",), together=True)) == []


async def test_a_model_that_is_gone_is_not_asked_again(make: Make, cloud: Cloud) -> None:
    pool = make(GROQ)
    cloud.answers(GROQ, (404, {"error": {"message": "The model does not exist"}}))
    with pytest.raises(ModelError):
        await answer(pool.line_up(TALK, "groq")[0])
    assert pool._record(GROQ, BIG).rests_until == math.inf
