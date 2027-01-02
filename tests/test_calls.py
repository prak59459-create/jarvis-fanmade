"""JARVIS calls the user, and does what was wanted for later."""

import asyncio

import pytest
from conftest import Cloud
from test_core import DELIVERED, Table, with_hands

from jarvis.core import calls, core
from jarvis.core.calls import Call, Reaction, Tone
from jarvis.core.cloud import GEMINI
from jarvis.core.events import Aside, Rings, Source, WaitsForYes
from jarvis.core.hands import CannotDo, Deed, Done, Leave
from jarvis.core.model import ModelError
from jarvis.core.router import Consent


@pytest.fixture
def table() -> Table:
    return Table()


@pytest.fixture(autouse=True)
def at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pauses are no longer than they have to be."""
    monkeypatch.setattr(calls, "_AGAIN", {Tone.TIMER: (0.0, 1), Tone.ALARM: (0.02, 2), Tone.NOTE: (0.02, 2)})
    monkeypatch.setattr(calls, "_ON_SECOND_THOUGHTS", 0.02)
    monkeypatch.setattr(core, "_ONE_BY_ONE", 0.001)


def hears(text: str) -> Reaction | None:
    """Like somebody who knows four words"""
    return {
        "止めて": Reaction(),
        "起きた": Reaction("おはようございます。"),
        "あと5分": Reaction("5分後にもう一度鳴らします。", later=300),
        "うん": Reaction(goes_on=True),
    }.get(text)


class Ring:
    """Somebody is being called at a table."""

    def __init__(self, table: Table, tone: Tone = Tone.ALARM) -> None:
        self.table = table
        self.calls = table.core.calls
        self.making = asyncio.create_task(self.calls.make(Call(tone, "7時です。", hears)))

    async def rings(self, times: int = 1) -> None:
        async with asyncio.timeout(2):
            while len(self.table.mouth.bells) < times or not self.calls.rings:
                await asyncio.sleep(0.001)

    async def falls_silent(self) -> None:
        self.table.mouth.bells[-1].over.set()
        async with asyncio.timeout(2):
            while self.calls.rings:
                await asyncio.sleep(0.001)

    @property
    async def reaction(self) -> Reaction | None:
        async with asyncio.timeout(2):
            return await self.making


async def test_it_rings_until_it_is_stopped(table: Table) -> None:
    ring = Ring(table)
    await ring.rings()
    assert table.heard == [(Source.NOTICE, "7時です。")]
    await table.say("止めて")
    assert await ring.reaction == Reaction()
    assert table.mouth.bells[0].over.is_set() and not ring.calls.now
    # To stop it is no part of the conversation, and takes no answer.
    assert table.heard == [] and not table.core.conversation.latest
    assert [e for e in table.events if isinstance(e, Rings)] == [Rings("alarm", "7時です。", 300), Rings()]


async def test_who_got_up_is_greeted(table: Table) -> None:
    ring = Ring(table)
    await ring.rings()
    await table.say("起きた")
    assert table.heard[-1] == (Source.INSTANT, "おはようございます。")


async def test_again_in_five_minutes(table: Table) -> None:
    ring = Ring(table)
    await ring.rings()
    await table.say("あと5分")
    assert table.heard[-1][1] == "5分後にもう一度鳴らします。"
    reaction = await ring.reaction
    assert reaction and reaction.later == 300


async def test_whatever_is_said_ends_it_and_is_answered(table: Table) -> None:
    ring = Ring(table)
    await ring.rings()
    await table.say("おはよう")
    assert await ring.reaction == Reaction()
    assert table.heard[-1] == (Source.INSTANT, "おはようございます。")


async def test_a_murmur_does_not_end_it(table: Table) -> None:
    ring = Ring(table)
    await ring.rings()
    await table.core.handle("うん", by_voice=True)
    assert ring.calls.rings and not ring.making.done()
    assert not ring.calls.understands("うん") and ring.calls.understands("止めて")
    await table.say("止めて")
    assert await ring.reaction


async def test_two_claps_end_it(table: Table) -> None:
    ring = Ring(table)
    await ring.rings()
    table.core.attend(0)
    assert await ring.reaction == Reaction()
    assert len(table.heard) == 1, "nobody is asked what they want"
    with table.mouth.hold():
        table.core.attend(0)
    assert table.heard == [(Source.INSTANT, "はい、何でしょうか。")]


async def test_who_has_stopped_it_by_hand_can_still_want_it_again(
    table: Table, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As on the iPad: who wants to talk to it first has to be able to hear themselves."""
    monkeypatch.setattr(calls, "_ON_SECOND_THOUGHTS", 60)
    ring = Ring(table)
    await ring.rings()
    assert ring.calls.hush() and not ring.calls.hush()
    await ring.falls_silent()
    assert ring.calls.understands("あと5分") and not ring.calls.understands("止めて")
    await table.say("あと5分")
    assert table.heard[-1] == (Source.INSTANT, "5分後にもう一度鳴らします。")
    reaction = await ring.reaction
    assert reaction and reaction.later == 300
    assert not ring.calls.understands("あと5分")


async def test_it_can_be_put_off_by_hand(table: Table, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(calls, "_ON_SECOND_THOUGHTS", 60)
    ring = Ring(table)
    await ring.rings()
    assert ring.calls.hush(300)
    assert await ring.reaction == Reaction(later=300)


async def test_to_stop_it_does_not_stop_the_work(table: Table) -> None:
    table.expert.scripts = [[DELIVERED, (going_on := asyncio.Event()), "杜甫です。"]]
    await table.say("春望の作者は誰？")
    ring = Ring(table)
    await ring.rings()
    assert await table.core.stop()
    assert await ring.reaction == Reaction()
    going_on.set()
    await table.quiet()
    assert table.heard[-1] == (Source.EXPERT, "杜甫です。")


async def test_it_rings_again_if_nobody_reacts(table: Table) -> None:
    ring = Ring(table)
    await ring.rings()
    await ring.falls_silent()
    assert ring.calls.now
    await ring.rings(2)
    await ring.falls_silent()
    assert await ring.reaction is None
    assert len(table.mouth.bells) == 2
    assert len(table.heard) == 1, "it is shown once"


async def test_who_reacts_late_is_not_called_again(table: Table, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(calls, "_AGAIN", {Tone.ALARM: (60, 2)})
    ring = Ring(table)
    await ring.rings()
    await ring.falls_silent()
    await table.say("あと5分")
    reaction = await ring.reaction
    assert reaction and reaction.later == 300 and len(table.mouth.bells) == 1


async def test_after_a_note_has_been_said_it_is_the_work_that_is_to_stop(
    table: Table, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(calls, "_AGAIN", {Tone.NOTE: (60, 2)})
    table.expert.scripts = [[DELIVERED, asyncio.Event()]]
    await table.say("春望の作者は誰？")
    ring = Ring(table, Tone.NOTE)
    await ring.rings()
    await ring.falls_silent()
    await table.say("止めて")
    assert table.heard[-1] == (Source.INSTANT, "止めました。")
    assert await ring.reaction == Reaction() and not table.core.tasks.active


async def test_who_was_stopped_by_hand_keeps_nobody_waiting(
    table: Table, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(calls, "_ON_SECOND_THOUGHTS", 60)
    first, second = Ring(table, Tone.TIMER), Ring(table, Tone.TIMER)
    await first.rings()
    assert first.calls.hush()
    await second.rings(2)
    # That is for the one that rings now.
    await table.say("あと5分")
    reaction = await second.reaction
    assert reaction and reaction.later == 300 and not first.making.done()
    first.making.cancel()


async def test_one_call_after_the_other(table: Table) -> None:
    first, second = Ring(table, Tone.TIMER), Ring(table, Tone.TIMER)
    await first.rings()
    await asyncio.sleep(0.005)
    assert len(table.mouth.bells) == 1
    await table.say("止めて")
    assert await first.reaction
    await second.rings(2)
    await table.say("止めて")
    assert await second.reaction


# What was wanted for later


def told(table: Table) -> list[str]:
    return [e.text for e in table.events if isinstance(e, Aside)]


async def test_what_can_be_seen_is_done_in_silence() -> None:
    table, hands = with_hands()
    await table.core.carry_out("電気をつけて", because="玄関のドアが開きました。")
    await table.quiet()
    assert hands.lit and table.mouth.replies == []
    assert told(table) == ["玄関のドアが開きました。照明をつけました。"]
    # Nobody has said anything.
    assert not table.core.conversation.latest


async def test_what_was_asked_for_is_told() -> None:
    table, hands = with_hands()
    hands.looks = True
    await table.core.carry_out("電気をつけて")
    await table.quiet()
    assert table.mouth.replies == [["♪", "照明をつけました。"]] and told(table) == []


async def test_what_fails_is_told() -> None:
    table, hands = with_hands()

    async def fail() -> None:
        raise why.pop()

    hands.takes, why = fail, [RuntimeError("broken"), CannotDo("電球が切れています。")]
    for reason in ("電球が切れています。", ""):
        await table.core.carry_out("電気をつけて")
        await table.quiet()
        chime, *said = table.mouth.replies.pop()
        assert chime == "♪" and "".join(said) == f"予約の「照明をつける」ができませんでした。{reason}"
    assert table.problems == ["「照明をつける」に失敗しました: broken"]


async def test_what_is_not_allowed_any_more_is_told() -> None:
    table, hands = with_hands()
    hands.leave = Leave.REFUSED
    await table.core.carry_out("電気をつけて")
    assert not hands.lit
    assert "しない設定" in table.heard[-1][1]


async def test_what_takes_a_yes_is_asked_when_it_is_time() -> None:
    table, hands = with_hands()
    hands.leave = Leave.ASK
    await table.core.carry_out("電気をつけて", because="玄関のドアが開きました。")
    assert table.heard == [
        (Source.NOTICE, "玄関のドアが開きました。「照明をつける」をしてもよろしいですか。")
    ]
    assert table.mouth.replies[-1][0] == "♪" and not hands.lit
    assert table.core.expects("はい") and not table.core.expects("うん") and not table.core.expects("寒いね")
    await table.say("はい")
    await table.quiet()
    assert hands.lit and table.heard[-1] == (Source.HANDS, "照明をつけました。")


async def test_what_was_agreed_to_is_not_asked_again() -> None:
    table, hands = with_hands()
    hands.leave = Leave.ASK
    await table.core.carry_out("電気をつけて", agreed="照明をつける")
    await table.quiet()
    assert hands.lit and table.heard == []
    # A yes to one thing is none to another.
    await table.core.carry_out("電気を消して", agreed="照明をつける")
    assert hands.lit and table.core.asks


async def test_nobody_is_there_to_say_yes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(core, "_QUESTION_LIMIT", 0.01)
    table, hands = with_hands()
    hands.leave = Leave.ASK
    await table.core.carry_out("電気をつけて")
    await asyncio.sleep(0.03)
    assert not hands.lit and not table.core.asks
    assert table.heard[-1][1] == "予約の「照明をつける」ができませんでした。お返事がありませんでした。"


async def test_who_talks_about_something_else_has_heard_it() -> None:
    table, hands = with_hands()
    hands.leave = Leave.ASK
    await table.core.carry_out("電気をつけて")
    await table.say("おはよう")
    assert not hands.lit and table.heard[-1][1] == "おはようございます。"


async def test_one_question_after_the_other() -> None:
    table, hands = with_hands()
    hands.leave = Leave.ASK
    await table.say("電気をつけて")
    later = asyncio.create_task(table.core.carry_out("電気を消して"))
    await asyncio.sleep(0.01)
    # A yes to the first must not be taken for one to the second.
    assert sum(isinstance(e, WaitsForYes) and e.now for e in table.events) == 1
    await table.say("はい")
    await table.quiet()
    assert hands.lit
    await later
    await table.say("はい")
    await table.quiet()
    assert not hands.lit


async def test_the_expert_answers_when_it_is_time(table: Table) -> None:
    table.quick.scripts = [["寒いですね。"]]
    await table.say("今日は寒いね")
    table.expert.scripts = [[DELIVERED, "杜甫です。"]]
    await table.core.carry_out("春望の作者は誰？")
    await table.quiet()
    assert table.mouth.replies[-1] == ["♪", "「春望の作者は誰」の件です。", "杜甫です。"]
    # What was talked about meanwhile has nothing to do with it.
    assert "寒い" not in str(table.expert.asked[-1])


async def test_the_expert_can_fail_when_it_is_time(table: Table) -> None:
    table.expert.scripts = [[DELIVERED, RuntimeError("no idea")]]
    await table.core.carry_out("春望の作者は誰？")
    await table.quiet()
    assert table.heard[-1][1].startswith("予約の「春望の作者は誰?」ができませんでした。")
    assert table.mouth.replies[-1][0] == "♪"


async def test_before_it_goes_out_the_user_is_asked_when_it_is_time(
    cloud: Cloud, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(core, "_QUESTION_LIMIT", 0.05)
    table = Table(consent=Consent.ASK)
    cloud.has_key(GEMINI)
    table.connect(cloud)
    table.expert.scripts = [[ModelError("no idea")]]
    await table.core.carry_out("春望の作者は誰？")
    await table.is_asked()
    (asked,) = [text for source, text in table.heard if source is Source.NOTICE]
    assert asked.startswith("「春望の作者は誰」の件です。") and asked.endswith("聞いてもよろしいですか。")
    await asyncio.sleep(0.1)
    assert table.heard[-1][1].endswith("ができませんでした。お返事がありませんでした。")
    assert cloud.asked(GEMINI) == []


async def test_something_that_is_about_to_happen_is_told() -> None:
    table, hands = with_hands()

    async def do() -> Done:
        return Done("60秒後にシャットダウンします。")

    def grasp(text: str) -> Deed:
        return Deed("シャットダウンする", do, warns=True)

    hands.grasp = grasp  # type: ignore[method-assign]
    await table.core.carry_out("シャットダウンして")
    await table.quiet()
    assert table.mouth.replies == [["♪", "60秒後にシャットダウンします。"]]


async def test_what_is_not_there_any_more_is_told() -> None:
    table, hands = with_hands()

    def grasp(text: str) -> Deed:
        raise CannotDo("家電につながっていません。")

    hands.grasp = grasp  # type: ignore[method-assign]
    await table.core.carry_out("電気をつけて")
    assert table.heard == [
        (Source.HANDS, "予約の「電気をつけて」ができませんでした。家電につながっていません。")
    ]
