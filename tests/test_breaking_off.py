"""An answer that breaks off because Ollama, its model or an AI service has gone: it is given once more."""

import asyncio

from conftest import CUT, Cloud, events
from test_core import DELIVERED, Hands, Table

from jarvis.core import instant
from jarvis.core.cloud import GROQ
from jarvis.core.events import ErrandOver, Outcome, Source, State
from jarvis.core.model import Call, ModelError, ModelUnreachable
from jarvis.core.router import Consent

GONE = ModelUnreachable("unexpected EOF")
ANEW = (Source.NOTICE, instant.ANSWERS_ANEW)
STARTS = (Source.NOTICE, instant.STARTS_AGAIN)


class Ollama:
    """Comes back after so many looks, or never. It notes down for how long it was waited for."""

    starts_it = True

    def __init__(self, table: Table, looks: int | None = 0) -> None:
        self.waited: list[float] = []
        self._looks = looks
        table.here.keeper = self

    async def back(self, within: float) -> bool:
        self.waited.append(within)
        return self._looks is not None and len(self.waited) > self._looks


async def test_a_question_is_asked_again_if_the_model_has_ended() -> None:
    table = Table()
    Ollama(table)
    table.expert.scripts = [[DELIVERED, GONE], [DELIVERED, "3,776メートルです。"]]
    await table.say("富士山の高さは")
    await table.quiet()
    # Nobody has noticed anything.
    assert [text for _, text in table.heard][1:] == ["3,776メートルです。"]
    assert table.expert.asked[0] == table.expert.asked[1]
    assert not table.problems


async def test_ollama_is_waited_for() -> None:
    table = Table()
    ollama = Ollama(table, looks=1)
    table.expert.scripts = [[GONE], [DELIVERED, "3,776メートルです。"]]
    await table.say("富士山の高さは")
    await table.quiet()
    assert table.heard[0] == STARTS
    assert table.expert.asked[1:]
    assert ollama.waited[0] == 0 and ollama.waited[1] >= 10


async def test_what_was_half_said_is_said_anew() -> None:
    table = Table()
    Ollama(table, looks=1)
    table.expert.scripts = [
        [DELIVERED, "空気が光を散らすからです。", "とくに青い", GONE],
        [DELIVERED, "空気が光を散らし、", "青い光がよく散るからです。"],
    ]
    await table.say("空はなぜ青いの")
    await table.quiet()
    answer = "空気が光を散らし、青い光がよく散るからです。"
    assert table.heard[1:] == [
        (Source.EXPERT, "空気が光を散らすからです。"),
        STARTS,
        ANEW,
        (Source.EXPERT, answer),
    ]
    # Only the whole one counts.
    assert table.core.conversation.last_reply() == answer
    (over,) = [event for event in table.events if isinstance(event, ErrandOver)]
    assert (over.outcome, over.answer) == (Outcome.DONE, answer)
    # Each part is read, and then the next one may begin.
    assert table.mouth.replies[1:] == [
        ["空気が光を散らすからです。"],
        ["考えるためのモデルを、起動し直しています。", "少しお待ちください。"],
        ["途中で切れてしまったので、もう一度はじめから答えます。"],
        [answer],
    ]


async def test_it_is_tried_again_only_once() -> None:
    table = Table()
    Ollama(table)
    table.expert.scripts = [[DELIVERED, "一つ目は、", GONE], [DELIVERED, "一つ目は、赤。", GONE], ["赤。"]]
    await table.say("空はなぜ青いの")
    await table.quiet()
    assert len(table.expert.asked) == 2
    assert table.heard[-1] == (Source.NOTICE, instant.EXPERT_UNREACHABLE)


async def test_if_ollama_does_not_come_back_that_is_told() -> None:
    table = Table()
    Ollama(table, looks=None)
    table.expert.scripts = [[DELIVERED, GONE]]
    await table.say("空はなぜ青いの")
    await table.quiet()
    assert table.heard[1:] == [STARTS, (Source.NOTICE, instant.EXPERT_UNREACHABLE)]
    assert "Ollama が動いていません" in table.problems[-1]


async def test_if_nobody_starts_ollama_again_it_is_not_waited_for() -> None:
    table = Table()
    Ollama(table, looks=None).starts_it = False
    table.expert.scripts = [[DELIVERED, GONE]]
    await table.say("空はなぜ青いの")
    await table.quiet()
    assert table.heard[1:] == [(Source.NOTICE, instant.EXPERT_UNREACHABLE)]


async def test_another_mistake_is_not_made_twice() -> None:
    table = Table()
    Ollama(table)
    table.expert.scripts = [[DELIVERED, ModelError("requires more system memory")]]
    await table.say("空はなぜ青いの")
    await table.quiet()
    assert len(table.expert.asked) == 1
    assert table.heard[-1] == (Source.NOTICE, instant.EXPERT_FAILED)


async def test_whoever_may_be_asked_outside_takes_over_at_once(cloud: Cloud) -> None:
    table = Table(consent=Consent.GIVEN)
    ollama = Ollama(table)
    cloud.answers(GROQ, events("空気が青い光をよく散らすからです。"))
    table.connect(cloud)
    Ollama(table)
    table.expert.scripts = [[DELIVERED, "空気が", "光を散らすからです。", GONE]]
    await table.say("空はなぜ青いの")
    await table.quiet()
    assert table.heard[1:] == [
        (Source.EXPERT, "空気が光を散らすからです。"),
        ANEW,
        (Source.EXPERT, "空気が青い光をよく散らすからです。"),
    ]
    assert not ollama.waited


async def test_an_answer_from_outside_that_breaks_off_is_given_here(cloud: Cloud) -> None:
    table = Table(consent=Consent.GIVEN)
    cloud.answers(GROQ, [*events("空気が光を散らすからです。", "とくに")[:-1], CUT])
    table.connect(cloud)
    table.core.prefer(GROQ.id)
    table.expert.scripts = [[DELIVERED, "空気が青い光をよく散らすからです。"]]
    await table.say("空はなぜ青いの")
    await table.quiet()
    said = table.heard
    assert said[-2:] == [ANEW, (Source.EXPERT, "空気が青い光をよく散らすからです。")]
    assert table.core.conversation.last_reply() == "空気が青い光をよく散らすからです。"


async def test_before_it_is_asked_outside_ollama_gets_its_chance(cloud: Cloud) -> None:
    """Otherwise the user would be asked whether a service may be asked."""
    table = Table()
    Ollama(table, looks=1)
    cloud.answers(GROQ, events("雲の上の答えです。"))
    table.connect(cloud)
    table.expert.scripts = [[DELIVERED, GONE], [DELIVERED, "手元の答えです。"]]
    await table.say("空はなぜ青いの")
    await table.quiet()
    assert table.heard[-1] == (Source.EXPERT, "手元の答えです。")
    assert not cloud.asked(GROQ)


async def test_nothing_is_done_twice() -> None:
    hands = Hands()
    table = Table(hands=hands)
    Ollama(table)
    table.expert.scripts = [[DELIVERED, Call("light", {"on": True})], [GONE], ["つけました。"]]
    await table.say("暗いので電気をどうにかして")
    await table.quiet()
    assert len(hands.done) == 1
    assert table.heard[-2:] == [
        (Source.HANDS, "照明をつけました。そのあとは、途中で止まってしまいました。"),
        (Source.NOTICE, instant.EXPERT_UNREACHABLE),
    ]


async def test_what_was_only_looked_at_can_be_looked_at_again() -> None:
    hands = Hands()
    table = Table(hands=hands)
    Ollama(table)
    table.expert.scripts = [
        [DELIVERED, Call("read", {})],
        [GONE],
        [DELIVERED, Call("read", {})],
        ["照明を消しなさい、と書いてあります。"],
    ]
    await table.say("電気の説明書に何が書いてあるか読んで")
    await table.quiet()
    assert table.heard[-1] == (Source.EXPERT, "照明を消しなさい、と書いてあります。")


async def test_nobody_hears_of_it_if_it_was_to_be_done_later() -> None:
    table = Table()
    Ollama(table, looks=1)
    table.expert.scripts = [[DELIVERED, GONE], [DELIVERED, "3,776メートルです。"]]
    await table.core.carry_out("富士山の高さを教えて")
    await table.quiet()
    assert STARTS not in table.heard


async def test_stopping_ends_the_waiting_too() -> None:
    table = Table()

    ollama = Ollama(table)

    async def never(within: float) -> bool:
        if within:
            await asyncio.Event().wait()
        return False

    ollama.back = never  # type: ignore[method-assign]
    table.expert.scripts = [[DELIVERED, GONE]]
    await table.say("空はなぜ青いの")
    async with asyncio.timeout(2):
        while STARTS[1] not in [text for _, text in table.heard]:
            await asyncio.sleep(0.001)
    await table.say("止めて")
    assert not table.core.tasks.active
    assert table.heard[-1] == (Source.INSTANT, instant.STOPPED)


async def test_it_is_shown_that_jarvis_thinks_again() -> None:
    table = Table()
    Ollama(table, looks=1)
    table.expert.scripts = [[DELIVERED, "まず。", GONE], [DELIVERED, "はい。"]]
    await table.say("空はなぜ青いの")
    await table.quiet()
    thinks, writes = State.THINKING, State.GENERATING
    assert table.states[:4] == [thinks, writes, thinks, writes]
