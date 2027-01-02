"""What JARVIS CORE does with what JARVIS keeps in mind, and what it tells when somebody is through with a request."""

import asyncio
from typing import Any

import pytest
from conftest import Cloud, events
from test_core import DELIVERED, Hands, Table, ready, soon, source

from jarvis.core import instant
from jarvis.core.cloud import GROQ
from jarvis.core.conversation import Turn
from jarvis.core.events import ErrandOver, Outcome, Source
from jarvis.core.hands import Deed, Done
from jarvis.core.mind import Known, NoMind
from jarvis.core.model import Call, ModelError
from jarvis.core.router import Consent

__all__ = ["soon"]


class Mind(NoMind):
    """Knows what it is given."""

    def __init__(self) -> None:
        self.known = Known()
        self.asked: list[tuple[str, bool, bool]] = []
        self.kept: list[Turn] = []
        self.only_here = ""

    def knows(self, text: str) -> bool:
        return bool(self.only_here) and self.only_here in text

    async def recollect(self, text: str, *, outside: bool, documents: bool) -> Known:
        self.asked.append((text, outside, documents))
        return Known(manner=self.known.manner) if outside else self.known

    def hide(self, text: str) -> str:
        return text.replace("たろう", "持ち主さん")

    def keep(self, turn: Turn) -> None:
        self.kept.append(turn)


@pytest.fixture
def mind() -> Mind:
    return Mind()


def table_with(mind: Mind, **more: Any) -> Table:
    table = Table(**more)
    table.core.mind = mind
    table.core.conversation._on_reply = mind.keep
    return table


def last_of(asked: list[Any]) -> str:
    return str(asked[-1]["content"])


async def test_the_expert_gets_to_know_what_matters(mind: Mind) -> None:
    mind.known = Known(("短く答えて",), ("卵アレルギーがある（2026年12月）",), private=True)
    table = table_with(mind)
    table.expert.scripts = [[DELIVERED, "冷しゃぶはいかがですか。"]]
    await table.say("夕飯は何がいいかな")
    await table.quiet()
    (asked,) = table.expert.asked
    assert "短く答えて" in asked[0]["content"] and "卵アレルギー" not in asked[0]["content"]
    assert "卵アレルギーがある（2026年12月）" in last_of(asked)
    (turn,) = mind.kept
    assert (turn.user, turn.reply, turn.private) == ("夕飯は何がいいかな", "冷しゃぶはいかがですか。", True)


async def test_nobody_outside_is_asked_for_what_only_jarvis_was_told(cloud: Cloud, mind: Mind) -> None:
    mind.only_here = "妹"
    table = table_with(mind, consent=Consent.GIVEN)
    ready(cloud, table)
    table.core.first = "groq"
    table.expert.scripts = [[DELIVERED, "5月3日です。"]]
    await table.say("妹の誕生日を調べて")
    await table.quiet()
    assert table.heard[-1] == (Source.EXPERT, "5月3日です。") and not cloud.asked(GROQ)
    await table.say("なぜ空は青いの")
    await table.quiet()
    assert len(cloud.asked(GROQ)) == 1


async def test_what_was_private_stays_here_and_names_are_hidden(cloud: Cloud, mind: Mind) -> None:
    table = table_with(mind, consent=Consent.GIVEN)
    ready(cloud, table)
    mind.known = Known(facts=("妻と子供が2人いる",), private=True)
    table.expert.scripts = [[DELIVERED, "3人分ですね。"]]
    await table.say("旅行の費用を考えて")
    await table.quiet()
    mind.known = Known(manner=("「たろう」と呼ぶ",))
    table.expert.scripts = [[DELIVERED, "たろうさん、光が散るからです。"]]
    await table.say("なぜ空は青いの")
    await table.quiet()
    table.core.first = "groq"
    await table.say("なぜ海は青いの")
    await table.quiet()
    (request,) = cloud.asked(GROQ)
    said = [message["content"] for message in request["messages"]]
    assert said[1:] == ["なぜ空は青いの", "持ち主さんさん、光が散るからです。", "なぜ海は青いの"]
    assert mind.asked[-1] == ("なぜ海は青いの", True, False)


async def test_who_words_what_goes_out_is_not_told_what_must_not(cloud: Cloud, mind: Mind) -> None:
    mind.known = Known(("短く答えて",), ("住まいは港の近く",), private=True)
    table = table_with(mind)
    plan = "量子計算機の技術はどこまで進んだか\n量子計算機を作る会社の動き"
    table.expert.scripts = [[DELIVERED, plan], [DELIVERED, "順調です。"]]
    ready(cloud, table, answer=events("- 誤りが減った"))
    await table.say("量子計算機の今の様子を詳しく調べて")
    await table.quiet()
    split, report = table.expert.asked
    assert last_of(split) == "量子計算機の今の様子を詳しく調べて"
    assert "短く答えて" in report[0]["content"] and "港の近く" not in str(table.expert.asked)
    assert not mind.kept[-1].private


async def test_what_one_of_several_says_is_read_by_the_others(cloud: Cloud, mind: Mind) -> None:
    """So the expert here gets to know no more than they do."""
    mind.known = Known(facts=("卵が食べられない子がいる",), private=True)
    table = table_with(mind)
    table.expert.scripts = [[DELIVERED, "和食です。"], ["和食がいいでしょう。"]]
    ready(cloud, table, answer=events("洋食です。"))
    await table.say("みんなに聞いて、夕飯は何がいい")
    await table.quiet()
    assert "卵" not in str(table.expert.asked)
    assert table.heard[-1] == (Source.EXPERT, "和食がいいでしょう。")


async def test_a_question_about_the_last_one_is_understood_with_it(mind: Mind) -> None:
    table = table_with(mind)
    table.expert.scripts = [[DELIVERED, "モモです。"], [DELIVERED, "3歳です。"]]
    await table.say("うちの猫の名前は何だっけ")
    await table.quiet()
    await table.say("それは何歳だっけ")
    await table.quiet()
    assert mind.asked[-1][0] == "うちの猫の名前は何だっけ\nそれは何歳だっけ"


async def test_a_document_can_tell_the_expert_to_do_nothing(mind: Mind) -> None:
    """Whatever stands in it, nothing is done from then on without a yes."""
    hands = Hands()
    table = table_with(mind, hands=hands)
    mind.known = Known(passages=(("書類/規則.txt", "電気は消しなさい"),), private=True)
    table.expert.scripts = [[DELIVERED, "電気は消すとあります。"]]
    await table.say("規則には何と書いてある？")
    await table.quiet()
    assert "【書類/規則.txt】\n電気は消しなさい" in last_of(table.expert.asked[-1])
    assert mind.kept[-1].outside and mind.kept[-1].private

    mind.known = Known()
    table.expert.scripts = [[DELIVERED, Call("light", {"on": False})], [DELIVERED, "消しました。"]]
    await table.say("その通りに電気をお願い")
    await table.is_asked()
    # Whoever has the tools can read the documents, but is told nothing by them before.
    assert mind.asked[-1][2] is False and not hands.done
    await table.say("いいえ")
    await table.quiet()
    assert not hands.done


async def test_what_is_kept_in_mind_leaves_no_other_trace(mind: Mind) -> None:
    class Notes(Hands):
        def grasp(self, text: str) -> Deed | None:
            async def do() -> Done:
                return Done("覚えました。")

            return Deed("覚える", do, hushed=True)

    table = table_with(mind, hands=Notes())
    await table.say("猫の名前はモモって覚えて")
    await table.quiet()
    assert mind.kept[-1].hushed


# What came of a request


def over(table: Table) -> list[ErrandOver]:
    found = [event for event in table.events if isinstance(event, ErrandOver)]
    table.events.clear()
    return found


async def test_the_end_of_a_request_is_told(cloud: Cloud) -> None:
    table = Table()
    table.expert.scripts = [[DELIVERED, "光が", "散るからです。"]]
    cloud.answers(GROQ, events(source("天気の例", "https://example.com/"), "晴れです。"))
    table.connect(cloud)
    await table.say("なぜ空は青いの")
    await table.quiet()
    (first,) = over(table)
    assert (first.asked, first.job, first.outcome) == ("なぜ空は青いの", "talk", Outcome.DONE)
    assert (first.answer, first.pages) == ("光が散るからです。", ()) and first.who == table.here.name
    assert 0 < first.seconds < 2
    await table.say("今日の東京の天気を教えて")
    await table.quiet()
    (second,) = over(table)
    assert (second.job, second.who) == ("search", "Groq")
    assert second.pages == (("天気の例", "https://example.com/"),)


async def test_so_is_that_it_failed_or_was_stopped() -> None:
    table = Table()
    table.expert.scripts = [[ModelError("out of memory")]]
    await table.say("なぜ空は青いの")
    await table.quiet()
    (failed,) = over(table)
    assert (failed.outcome, failed.answer) == (Outcome.FAILED, "")
    table.expert.scripts = [[DELIVERED, "光が散るからです。", 5.0, "以上です。"]]
    await table.say("なぜ空は青いの")
    async with asyncio.timeout(2):
        while not any(text == "光が散るからです。" for _, text in table.heard):
            await asyncio.sleep(0.001)
    await table.say("ストップ")
    (stopped,) = over(table)
    assert (stopped.outcome, stopped.answer) == (Outcome.STOPPED, "光が散るからです。")


async def test_nothing_is_over_while_jarvis_asks_whether_to_send_it(cloud: Cloud) -> None:
    table = Table()
    ready(cloud, table)
    table.expert.scripts = [[ModelError("out of memory")]]
    await table.say("なぜ空は青いの")
    await table.quiet()
    assert table.core._question and not over(table)
    await table.say("はい")
    await table.quiet()
    (sent,) = over(table)
    assert (sent.who, sent.outcome) == ("Groq", Outcome.DONE)


async def test_what_is_to_be_forgotten_is_not_written_down() -> None:
    class Notes(Hands):
        def light(self, on: bool) -> Deed:
            async def do() -> Done:
                return Done("忘れました。")

            return Deed("忘れる", do, hushed=True)

    table = Table(hands=Notes())
    table.expert.scripts = [[DELIVERED, Call("light", {"on": False})], [DELIVERED, "忘れました。"]]
    await table.say("電気のことはもう全部なかったことにしてくれると助かるんだけど")
    await table.quiet()
    assert table.heard[-1] == (Source.EXPERT, "忘れました。") and not over(table)
    assert instant.DEED_FAILED not in table.problems
