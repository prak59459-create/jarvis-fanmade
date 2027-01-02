"""A question that is looked up from several sides at once, and several AIs who talk something over."""

import asyncio
from collections.abc import Mapping
from typing import Any

import pytest
from conftest import Cloud, StubServer, events
from test_core import DELIVERED, Table, soon, source

from jarvis.config import home
from jarvis.core import instant, prompts
from jarvis.core.cloud import GEMINI, GROQ
from jarvis.core.events import (
    Asking,
    ErrandOver,
    Errands,
    LookedUp,
    Opinion,
    Outcome,
    PartLookedUp,
    Source,
    State,
)
from jarvis.core.instant import Work
from jarvis.core.model import ModelError, ModelUnreachable
from jarvis.core.pool import Pool
from jarvis.core.router import Consent
from jarvis.core.usage import Usage

__all__ = ["soon"]

ASKED = "量子計算機の今の様子を詳しく調べて"
TECHNIQUE, COMPANIES = "量子計算機の技術はどこまで進んだか", "量子計算機を作る会社の2026年の動き"
SPLIT = f"1. {TECHNIQUE}\n・{COMPANIES}\n"
PLAN = [DELIVERED, SPLIT]
OPENING = instant.starting(Work.RESEARCH)
BROKEN = (500, {"error": {"message": "broken"}})
BUSY = (429, {"error": {"message": "slow down"}})
SHELVES = {
    TECHNIQUE: events(
        0.05,
        source("技術の例", "https://example.com/t"),
        source("二つ目", "https://example.com/2"),
        "- 誤りが減った",
    ),
    COMPANIES: events(
        source("会社の例", "https://example.com/c"),
        source("技術の例", "https://example.com/t"),
        "- 新しい機械が出た",
    ),
}


def library(shelves: Mapping[str, Any] = SHELVES) -> Any:
    """Answers each question with what stands there to it."""
    return lambda request: shelves[request["messages"][-1]["content"]]


def researching(cloud: Cloud, *scripts: list[Any], answers: Any = None, **more: Any) -> Table:
    table = Table(**more)
    table.expert.scripts = list(scripts)
    cloud.answers(GROQ, *(answers or [library()]))
    table.connect(cloud)
    return table


def those[T](table: Table, kind: type[T]) -> list[T]:
    return [event for event in table.events if isinstance(event, kind)]


async def test_a_question_is_looked_up_from_several_sides(cloud: Cloud) -> None:
    table = researching(cloud, PLAN, [DELIVERED, "誤りが減り、", "新しい機械も出ました。"])
    await table.say(ASKED)
    assert table.heard == [(Source.INSTANT, OPENING)]
    await table.quiet()
    assert table.heard == [(Source.EXPERT, "誤りが減り、新しい機械も出ました。")]

    # Nobody gets to read more than one of the questions.
    requests = [request["messages"] for request in cloud.asked(GROQ)]
    assert sorted(len(messages) for messages in requests) == [2, 2]
    assert {messages[1]["content"] for messages in requests} == {TECHNIQUE, COMPANIES}
    assert {(asking.who, asking.what, asking.search) for asking in those(table, Asking)} == {
        ("Groq", TECHNIQUE, True),
        ("Groq", COMPANIES, True),
    }
    found = {finding.question: finding for finding in those(table, PartLookedUp)}
    assert found[COMPANIES].text == "- 新しい機械が出た" and found[COMPANIES].pages[0][0] == "会社の例"

    # The report is made from what was found, and rests on all of it.
    plan, report = table.expert.asked
    assert plan[-1]["content"] == ASKED
    assert f"【{TECHNIQUE}】\n- 誤りが減った\n\n【{COMPANIES}】\n- 新しい機械が出た" in report[-1]["content"]
    (looked_up,) = those(table, LookedUp)
    assert [title for title, _ in looked_up.pages] == ["技術の例", "会社の例", "二つ目"]
    (over,) = those(table, ErrandOver)
    assert (
        over.answer.startswith("誤りが減り、新しい機械も出ました。\n\n【") and "- 誤りが減った" in over.answer
    )
    assert (over.who, over.pages, over.outcome) == ("Groq、scripted", looked_up.pages, Outcome.DONE)
    assert table.core.conversation.latest and table.core.conversation.latest.looked_up

    # Each part was to be seen as long as somebody was at it.
    *_, all_at_work = (errands.now for errands in those(table, Errands) if len(errands.now) == 3)
    assert [(errand.title, errand.who) for errand in all_at_work] == [
        (ASKED, ""),
        (TECHNIQUE, "Groq"),
        (COMPANIES, "Groq"),
    ]
    assert {errand.doing for errand in all_at_work} == {State.SEARCHING}
    assert table.states == [State.THINKING, State.SEARCHING, State.THINKING, State.GENERATING, State.IDLE]


async def test_the_models_of_a_service_take_turns(cloud: Cloud) -> None:
    table = researching(cloud, PLAN, [DELIVERED, "以上です。"])
    await table.say(ASKED)
    await table.quiet()
    assert {request["model"]: request["messages"][1]["content"] for request in cloud.asked(GROQ)} == {
        "openai/gpt-oss-120b": TECHNIQUE,
        "openai/gpt-oss-20b": COMPANIES,
    }


async def test_one_question_takes_one_search(cloud: Cloud) -> None:
    table = researching(cloud, [DELIVERED, "量子計算機の今の様子"], answers=[events("順調です。")])
    await table.say(ASKED)
    await table.quiet()
    assert [text for _, text in table.heard] == [OPENING, "順調です。"]
    (request,) = cloud.asked(GROQ)
    assert request["messages"][-1]["content"] == ASKED
    assert not those(table, PartLookedUp)


def test_how_a_request_was_split() -> None:
    plan = "分けると、次のようになります:\n\n1. 2027年の予定\n(2) **値段の動き**\n- 「使い道」\n・使い道\n④四つ目の問い"
    assert prompts.questions_in(plan) == ["2027年の予定", "値段の動き", "四つ目の問い"]
    assert prompts.questions_in("") == prompts.questions_in("あ" * 300) == []


async def test_somebody_outside_splits_it_if_nobody_here_can(cloud: Cloud) -> None:
    def answer(request: Any) -> Any:
        asked = request["messages"][-1]["content"]
        return SHELVES.get(asked) or events(SPLIT if asked == ASKED else "まとめると、順調です。")

    table = researching(cloud, *[[ModelUnreachable("refused")]] * 2, answers=[answer])
    cloud.answers(GEMINI, events("聞かれていません。"))
    await table.say(ASKED)
    await table.quiet()
    assert [text for _, text in table.heard] == [OPENING, "まとめると、順調です。"]
    # Only who searches gets to read it anyway. Nobody has asked the user about the others.
    assert len(cloud.asked(GROQ)) == 4 and not cloud.asked(GEMINI)
    first = those(table, Asking)[0]
    assert (first.what, first.search) == ("", False)


async def test_what_could_not_be_looked_up_is_left_open(cloud: Cloud) -> None:
    table = researching(
        cloud,
        PLAN,
        [DELIVERED, "会社の動きだけ分かりました。"],
        answers=[library({**SHELVES, TECHNIQUE: BROKEN})],
    )
    await table.say(ASKED)
    await table.quiet()
    assert table.heard[-1] == (Source.EXPERT, "会社の動きだけ分かりました。")
    assert {finding.question: finding.text for finding in those(table, PartLookedUp)}[TECHNIQUE] == ""
    assert f"【{TECHNIQUE}】\n（調べられませんでした）" in table.expert.asked[1][-1]["content"]


async def test_a_short_rest_is_waited_for_once(cloud: Cloud, stub: StubServer) -> None:
    stub.headers["Retry-After"] = "1"
    table = researching(cloud, PLAN, [DELIVERED, "以上です。"], answers=[BUSY, BUSY, BUSY, BUSY, library()])
    await table.say(ASKED)
    await table.quiet()
    assert table.heard[-1] == (Source.EXPERT, "以上です。")
    assert len([finding for finding in those(table, PartLookedUp) if finding.text]) == 2
    assert len(cloud.asked(GROQ)) <= 6


async def test_when_nothing_is_found(cloud: Cloud) -> None:
    table = researching(cloud, PLAN, answers=[BROKEN])
    await table.say(ASKED)
    await table.quiet()
    assert [text for _, text in table.heard] == [OPENING, instant.SEARCH_FAILED]
    assert [over.outcome for over in those(table, ErrandOver)] == [Outcome.FAILED]


async def test_when_it_takes_too_long(cloud: Cloud, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("jarvis.core.inquiry._ALL_FOUND_LIMIT", 0.3)
    shelves = {**SHELVES, TECHNIQUE: events(1.0, "遅い。")}
    table = researching(cloud, PLAN, [DELIVERED, "会社の動きだけ分かりました。"], answers=[library(shelves)])
    await table.say(ASKED)
    await table.quiet()
    assert table.heard[-1] == (Source.EXPERT, "会社の動きだけ分かりました。")
    assert {finding.question: finding.text for finding in those(table, PartLookedUp)}[TECHNIQUE] == ""


async def test_when_nobody_can_put_it_together(cloud: Cloud) -> None:
    shelves = library()

    def answer(request: Any) -> Any:
        return shelves(request) if request["messages"][-1]["content"] in SHELVES else BROKEN

    table = researching(cloud, PLAN, [ModelError("out of memory")], answers=[answer])
    await table.say(ASKED)
    await table.quiet()
    assert "".join(text for _, text in table.heard[1:]) == instant.NOT_PUT_TOGETHER
    (over,) = those(table, ErrandOver)
    assert "- 誤りが減った" in over.answer


async def test_it_can_be_stopped(cloud: Cloud) -> None:
    shelves = {TECHNIQUE: events(1.0, "遅い。"), COMPANIES: events(1.0, "遅い。")}
    table = researching(cloud, PLAN, answers=[library(shelves)])
    await table.say(ASKED)
    async with asyncio.timeout(2):
        while len(cloud.asked(GROQ)) < 2:
            await asyncio.sleep(0.001)
    await table.say("やめて")
    await table.quiet()
    assert [text for _, text in table.heard] == [OPENING, instant.STOPPED]
    assert those(table, Errands)[-1].now == ()
    assert not those(table, PartLookedUp)


async def test_without_anybody_who_searches_there_is_nothing_to_split() -> None:
    table = Table()
    table.expert.scripts = [[DELIVERED, "詳しくは分かりません。"]]
    await table.say(ASKED)
    await table.quiet()
    assert table.heard[-1] == (Source.EXPERT, "詳しくは分かりません。")
    assert len(table.expert.asked) == 1


async def test_the_last_requests_of_a_day_are_not_used_up(cloud: Cloud) -> None:
    table = researching(cloud, answers=[events("順調です。")])
    table.core.pool = Pool(table.here, Usage(home(), daily_requests=3, monthly_dollars=0), cloud.services)
    await table.say(ASKED)
    await table.quiet()
    assert table.heard[-1] == (Source.EXPERT, "順調です。")
    assert not table.expert.asked and len(cloud.asked(GROQ)) == 1


async def test_look_it_up_in_depth_goes_on_with_what_was_said(cloud: Cloud) -> None:
    report = [DELIVERED, "以上です。"]
    table = researching(cloud, [DELIVERED, "計算の新しい機械です。"], PLAN, report, PLAN, report)
    for said in ("量子計算機とは何", "詳しく調べて", "それを作る会社を詳しく調べて"):
        await table.say(said)
        await table.quiet()
    _, first, _, second, _ = table.expert.asked
    assert [message["content"] for message in first[1:]] == ["量子計算機とは何"]
    assert [message["content"] for message in second[1:]] == [
        "量子計算機とは何",
        "以上です。",
        "それを作る会社を詳しく調べて",
    ]


GARBLED = (400, {"error": {"message": "Parsing failed.", "code": "output_parse_failed"}})


async def test_what_a_service_can_not_read_itself_is_asked_once_more(cloud: Cloud) -> None:
    table = researching(cloud, answers=[GARBLED, events("晴れです。")])
    await table.say("今日の東京の天気を教えて")
    await table.quiet()
    assert table.heard[-1] == (Source.EXPERT, "晴れです。")
    first, second = cloud.asked(GROQ)
    assert first == second


async def test_but_not_again_and_again(cloud: Cloud) -> None:
    table = researching(cloud, answers=[GARBLED, GARBLED, events("晴れです。")])
    await table.say("今日の東京の天気を教えて")
    await table.quiet()
    assert table.heard[-1] == (Source.EXPERT, "晴れです。")
    models = [request["model"] for request in cloud.asked(GROQ)]
    assert models == ["openai/gpt-oss-120b"] * 2 + ["openai/gpt-oss-20b"]
    # It was bad luck, and no reason to leave the model alone.
    assert not table.core.pool.rest_before_search


TALK = "みんなで話し合って、朝型と夜型はどっちがいい"


async def test_several_talk_it_over(cloud: Cloud) -> None:
    table = Table()
    table.expert.scripts = [
        [DELIVERED, "朝型がいいです。"],
        ["やはり、", "人によります。"],
        ["体質に合わせるのが一番です。"],
    ]
    cloud.answers(GROQ, events(0.05, "夜型です。"), events("体質によります。"))
    table.connect(cloud)
    await table.say(TALK)
    await table.quiet()
    assert [text for _, text in table.heard] == [instant.TALKING_IT_OVER, "体質に合わせるのが一番です。"]
    assert {(said.title, said.text) for said in those(table, Opinion)} == {
        ("scripted の答え", "朝型がいいです。"),
        ("Groq の答え", "夜型です。"),
        ("scripted の見直した答え", "やはり、人によります。"),
        ("Groq の見直した答え", "体質によります。"),
    }
    # Each of them has read what the other said, and what they said themself.
    _, here, report = table.expert.asked
    assert [message["content"] for message in here[1:3]] == ["朝型と夜型はどっちがいい", "朝型がいいです。"]
    assert here[3]["content"].endswith("【グロック の答え】\n夜型です。")
    there = cloud.asked(GROQ)[1]["messages"]
    assert there[2] == {"role": "assistant", "content": "夜型です。"}
    assert there[3]["content"].endswith("【手元のモデル の答え】\n朝型がいいです。")
    # Only the last word counts.
    assert "人によります。" in report[-1]["content"] and "朝型がいいです。" not in report[-1]["content"]
    (over,) = those(table, ErrandOver)
    assert over.who == "scripted、Groq" and "【Groq の答え】\n体質によります。" in over.answer


async def test_who_has_nothing_to_add_is_taken_at_their_word(cloud: Cloud) -> None:
    table = Table()
    table.expert.scripts = [[DELIVERED, "朝型がいいです。"], ["それでも朝型です。"], ["意見が分かれました。"]]
    cloud.answers(GROQ, events("夜型です。"), BROKEN)
    table.connect(cloud)
    await table.say(TALK)
    await table.quiet()
    assert table.heard[-1] == (Source.EXPERT, "意見が分かれました。")
    assert "【グロック の答え】\n夜型です。" in table.expert.asked[2][-1]["content"]
    assert [said.who for said in those(table, Opinion) if said.reconsidered] == ["scripted"]


async def test_another_model_stands_in_for_one_that_has_to_rest(cloud: Cloud) -> None:
    table = Table()
    table.expert.scripts = [[DELIVERED, "朝型です。"], ["朝型です。"], ["意見が分かれました。"]]
    cloud.answers(GROQ, BUSY, events("夜型です。"), events("やはり夜型です。"))
    table.connect(cloud)
    await table.say(TALK)
    await table.quiet()
    assert table.heard[-1] == (Source.EXPERT, "意見が分かれました。")
    first, second, third = (request["model"] for request in cloud.asked(GROQ))
    assert first != second == third


async def test_nobody_talks_alone() -> None:
    table = Table(consent=Consent.GIVEN)
    table.expert.scripts = [[DELIVERED, "人によります。"]]
    await table.say(TALK)
    await table.quiet()
    assert table.heard[-1] == (Source.EXPERT, "人によります。")
    assert not those(table, Opinion)
