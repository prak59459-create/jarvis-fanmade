"""The listener with a scripted microphone: 1 is speech, 0 is silence, 2 are two claps, one block is 32 ms."""

import asyncio
import time
from collections.abc import AsyncGenerator, Iterator
from contextlib import contextmanager

import numpy as np
import pytest

from jarvis.core.name import NAME
from jarvis.voice.listener import Listener, Mode
from jarvis.voice.sound import MIC_BLOCK, MIC_RATE, Samples
from jarvis.voice.stt import Transcript
from jarvis.voice.vad import Endpointer

SECOND = round(MIC_RATE / MIC_BLOCK)


class Room:
    def __init__(self) -> None:
        self.audible = False
        self.saying = ""
        self.held = 0
        self.volumes = [1.0]

    def turn(self, volume: float) -> None:
        if volume != self.volumes[-1]:
            self.volumes.append(volume)

    @contextmanager
    def hold(self) -> Iterator[None]:
        self.held += 1
        yield
        self.held -= 1


class Recognizer:
    """Reads the texts one after the other; the last one again and again."""

    def __init__(self) -> None:
        self.texts: list[str] = []
        # What the user says in a few words while a television talks in long sentences.
        self.few_words = ""
        self.read: list[float] = []

    def transcribe(self, sound: Samples) -> Transcript:
        self.read.append(len(sound) / MIC_RATE)
        if self.few_words and self.read[-1] < 2:
            text = self.few_words
        else:
            text = self.texts.pop(0) if len(self.texts) > 1 else self.texts[0]
        return Transcript(text, tuple(np.linspace(0, self.read[-1], len(text) + 1)[1:]))


class Claps:
    def feed(self, block: Samples) -> bool:
        return bool(block[0] == 2)


class Ear:
    def __init__(self, mode: Mode = Mode.OPEN, idle_after: float = 0) -> None:
        self.room, self.stt = Room(), Recognizer()
        self.heard: list[str] = []
        self.modes: list[Mode] = []
        self.held_while_answering: list[int] = []
        self.claps = 0
        self.busy = False
        self.expected: tuple[str, ...] = ()
        self.opened = 0
        self.listener = Listener(
            Endpointer(lambda block: bool(block[0]), end_silence=0.6),
            self.stt,
            self.room,
            echo=lambda near, far: (near, near),
            claps=Claps(),
            on_heard=self._answer,
            on_claps=self._clapped,
            on_mode=self.modes.append,
            busy=lambda: self.busy,
            idle_after=idle_after,
            expects=lambda text: text in self.expected,
        )
        self.listener.mode = mode

    async def _answer(self, text: str, stopped: float) -> None:
        self.heard.append(text)
        self.held_while_answering.append(self.room.held)

    def _clapped(self, when: float) -> None:
        self.claps += 1

    async def hear(self, *sounds: tuple[float, ...], pause: float = 0.001) -> None:
        """For how many seconds, how loud, and how loud JARVIS is meanwhile."""

        async def microphone() -> AsyncGenerator[tuple[Samples, Samples]]:
            self.opened += 1
            for seconds, loud, *jarvis in sounds:
                for _ in range(max(1, round(seconds * SECOND))):
                    # Lets the recogniser, which works in its own thread, come back in between.
                    await asyncio.sleep(pause)
                    tone = np.tile(np.array([1, -1], np.float32), MIC_BLOCK // 2)
                    yield tone * loud, tone * sum(jarvis)

        await self.listener.run(microphone)


# In a conversation


async def test_an_utterance_is_heard() -> None:
    ear = Ear()
    ear.stt.texts = ["今日は寒いね"]
    await ear.hear((0.5, 0), (1, 1), (1, 0))
    assert ear.heard == ["今日は寒いね"]
    # It was read once, at the first pause, and not again at the end.
    assert len(ear.stt.read) == 1
    # JARVIS keeps quiet from the first word until the reply is under way.
    assert ear.held_while_answering == [1]
    assert ear.room.held == 0


async def test_what_follows_a_pause_is_read_anew() -> None:
    ear = Ear()
    ear.stt.texts = ["明日の", "明日の予定を教えて"]
    await ear.hear((1, 1), (0.4, 0), (1, 1), (1, 0))
    assert ear.heard == ["明日の予定を教えて"]
    assert ear.stt.read[1] > ear.stt.read[0] + 1


async def test_an_unfinished_sentence_gets_more_time() -> None:
    ear = Ear()
    ear.stt.texts = ["明日の予定を", "明日の予定を教えて"]
    await ear.hear((1, 1), (1, 0), (1, 1), (1, 0), pause=0.002)
    assert ear.heard == ["明日の予定を教えて"]


async def test_a_fixed_sentence_is_answered_at_once() -> None:
    ear = Ear()
    ear.stt.texts = ["今何時"]
    await ear.hear((1, 1), (0.5, 0), pause=0.002)
    assert ear.heard == ["今何時"]


async def test_after_the_name_there_is_time_for_a_breath() -> None:
    ear = Ear()
    ear.stt.texts = ["ジャービス", "ジャービス今日の天気を教えて"]
    await ear.hear((1, 1), (0.7, 0), (1, 1), (1, 0), pause=0.002)
    assert ear.heard == ["今日の天気を教えて"]


@pytest.mark.parametrize("text", ["", "あ", "えーっと", "。"])
async def test_noise_is_not_answered(text: str) -> None:
    ear = Ear()
    ear.stt.texts = [text]
    await ear.hear((0.3, 1), (1, 0))
    assert ear.heard == []
    assert ear.room.held == 0


async def test_the_user_can_go_on_while_the_reply_is_being_made() -> None:
    ear = Ear()
    ear.stt.texts = ["明日は雨かな", "傘は要るかな"]
    going_on = asyncio.Event()

    async def answer(text: str, stopped: float) -> None:
        ear.heard.append(text)
        await going_on.wait()

    ear.listener._on_heard = answer

    async def see() -> None:
        while len(ear.heard) < 2:
            await asyncio.sleep(0.001)
        going_on.set()

    await asyncio.gather(ear.hear((1, 1), (1, 0), (1, 1), (1, 0)), see())
    assert ear.heard == ["明日は雨かな", "傘は要るかな"]
    assert ear.room.held == 0


async def test_something_that_goes_wrong_is_over_with_the_utterance() -> None:
    ear = Ear()
    ear.stt.texts = ["明日は雨かな", "傘は要るかな"]
    answer = ear.listener._on_heard

    async def fail_once(text: str, stopped: float) -> None:
        ear.listener._on_heard = answer
        raise RuntimeError("no idea")

    ear.listener._on_heard = fail_once
    await ear.hear((1, 1), (1, 0), (1, 1), (1, 0))
    assert ear.heard == ["傘は要るかな"]
    assert ear.room.held == 0


# While JARVIS talks


async def test_jarvis_stops_for_the_user() -> None:
    ear = Ear()
    ear.room.audible = True
    ear.stt.texts = ["それより明日の天気を教えて"]
    await ear.hear((2, 1), (1, 0))
    assert ear.heard == ["それより明日の天気を教えて"]
    # First it lowers its voice, then it waits, and in the end it may be loud again.
    assert ear.room.volumes == [1, 0.3, 0, 1]


@pytest.mark.parametrize("text", ["", "うん", "へえ、そうなんだ"])
async def test_jarvis_goes_on_after_a_nod_or_a_cough(text: str) -> None:
    ear = Ear()
    ear.room.audible = True
    ear.stt.texts = [text]
    await ear.hear((0.4, 1), (0.4, 0), pause=0.002)
    # Not only at the end of the utterance, but as soon as it is known what it was.
    assert ear.room.volumes == [1, 0.3, 1]


async def test_jarvis_does_not_answer_its_own_echo() -> None:
    ear = Ear()
    ear.room.audible = True
    ear.room.saying = "明日の東京は晴れで、最高気温は12度です。"
    ear.stt.texts = ["東京は晴れで最高気温は12"]
    await ear.hear((1, 1), (1, 0))
    assert ear.heard == []
    # The user may repeat what they have heard once JARVIS is silent.
    ear.room.audible = False
    ear = Ear()
    ear.room.saying = "明日の東京は晴れです。"
    ear.stt.texts = ["東京は晴れ"]
    await ear.hear((1, 1), (1, 0))
    assert ear.heard == ["東京は晴れ"]


@pytest.mark.parametrize(
    ("after", "heard"),
    [
        # The last word of JARVIS itself
        ([(0.4, 1, 1)], []),
        # The user, who says the same right after JARVIS
        ([(0.1, 0), (0.5, 1)], ["どうぞ"]),
    ],
)
async def test_the_last_word_is_still_on_its_way_when_jarvis_is_silent(
    after: list[tuple[float, ...]], heard: list[str]
) -> None:
    ear = Ear()
    # By the clock it is: sound takes its time through both devices.
    ear.room.audible = False
    ear.room.saying = "起動しました。ご用件をどうぞ。"
    ear.stt.texts = ["どうぞ"]
    await ear.hear((2, 0, 1), *after, (1, 0))
    assert ear.heard == heard


@pytest.mark.parametrize(
    ("jarvis", "text", "heard"),
    [
        ((1, 0.1, 1, 0.01, 0.6, 0.1, 1), "二十七日", []),
        # Somebody else, while JARVIS says something
        ((0.01, 0.01, 0.01, 1, 1, 1, 1), "二十七日", ["二十七日"]),
        # A single word may sound like anything, and this one must not get lost.
        ((1, 0.1, 1, 0.01, 0.6, 0.1, 1), "ストップ", ["ストップ"]),
    ],
)
async def test_jarvis_is_known_by_its_sound_where_its_words_are_written_differently(
    jarvis: tuple[float, ...], text: str, heard: list[str]
) -> None:
    ear = Ear()
    ear.room.audible = True
    ear.room.saying = "今日は12月27日です。"
    ear.stt.texts = [text]
    syllables = zip((1, 0.1, 1, 0.01, 0.6, 0.1, 1), jarvis, strict=True)
    await ear.hear(*((0.13, loud, played) for loud, played in syllables), (1, 0))
    assert ear.heard == heard


# In standby


async def test_only_the_name_starts_a_conversation() -> None:
    ear = Ear(Mode.STANDBY)
    ear.stt.texts = ["今日は寒いね", "ジャービス今何時", "明日の天気は"]
    await ear.hear((1, 1), (1, 0), (1, 1), (1, 0), (1, 1), (1, 0))
    assert ear.heard == ["今何時", "明日の天気は"]
    assert ear.modes == [Mode.STANDBY, Mode.OPEN]


async def test_other_people_do_not_keep_jarvis_from_talking() -> None:
    ear = Ear(Mode.STANDBY)
    ear.room.audible = True
    ear.stt.texts = ["今日は寒いね"]
    held: list[int] = []

    async def watch() -> None:
        for _ in range(20):
            await asyncio.sleep(0.002)
            held.append(ear.room.held)

    await asyncio.gather(ear.hear((2, 1), (1, 0)), watch())
    assert set(held) == {0}
    assert ear.room.volumes == [1]


async def test_the_name_alone() -> None:
    ear = Ear(Mode.STANDBY)
    ear.stt.texts = ["ジャービス"]
    await ear.hear((0.8, 1), (1, 0))
    assert ear.heard == [NAME]


async def test_the_name_in_the_middle_of_other_talk() -> None:
    ear = Ear(Mode.STANDBY)
    ear.stt.texts = ["次のニュースです", "ニュースですジャービス", "今日の予定を教えて"]
    await ear.hear((4, 1), (1, 0), pause=0.002)
    assert ear.heard == ["今日の予定を教えて"]
    assert ear.modes == [Mode.STANDBY, Mode.OPEN]
    # Neither what was said before the name is read again, nor its last sound, which begins at 3 seconds.
    assert ear.stt.read == pytest.approx([2.4, 2.4, 1.0], abs=0.1)


async def test_the_name_tells_how_loud_the_user_is(monkeypatch: pytest.MonkeyPatch) -> None:
    ear = Ear(Mode.STANDBY)
    ear.stt.texts = ["次のニュースです", "ニュースですジャービス", "今日の予定を教えて"]
    looked_at: list[float] = []
    monkeypatch.setattr(ear.listener._endpointer.levels, "single_out", looked_at.append)
    await ear.hear((4, 1), (1, 0), pause=0.002)
    # Not what was said before it, which may have come from a television.
    assert looked_at == [pytest.approx(0.5, abs=0.1)]


async def test_a_television_that_goes_on_after_the_name() -> None:
    ear = Ear(Mode.STANDBY)
    ear.stt.texts, ear.stt.few_words = ["次のニュースです"], "ジャービス"
    await ear.hear((25, 0.1), (0.7, 0), (0.8, 1), (0.3, 0), (3, 0.15), (1, 0))
    assert ear.heard == [NAME]


async def test_nothing_but_the_name_in_the_middle_of_other_talk() -> None:
    ear = Ear(Mode.STANDBY)
    ear.stt.texts = ["次のニュースです", "ニュースですジャービス", ""]
    await ear.hear((3.2, 1), (1, 0), pause=0.002)
    assert ear.heard == [NAME]


async def test_another_word_on_television_is_not_the_name() -> None:
    for loud, modes in ((0.3, [Mode.STANDBY]), (1.0, [Mode.STANDBY, Mode.OPEN])):
        ear = Ear(Mode.STANDBY)
        ear.stt.texts = ["次のニュースです", "バイトをしながらメジャービス"]
        await ear.hear((6, 0.3), (1, 0), (1.6, loud), (1, 0))
        # Unless somebody says it who is louder than the television.
        assert ear.modes == modes


async def test_another_word_of_which_the_beginning_is_missing_is_not_the_name_either() -> None:
    ear = Ear(Mode.STANDBY)
    # What is searched begins later each time.
    ear.stt.texts = [
        "次のニュースです",
        "バイトをしながらメジャービス",
        "メジャービスしました",
        "目指しました",
    ]
    await ear.hear((5, 1), (1, 0), pause=0.002)
    assert ear.modes == [Mode.STANDBY]
    # Who calls after that is heard.
    ear = Ear(Mode.STANDBY)
    ear.stt.texts = [
        "次のニュースです",
        "バイトをしながらメジャービス",
        *["目指しました"] * 4,
        "ジャービス今何時",
    ]
    await ear.hear((7, 1), (1, 0), pause=0.002)
    assert ear.modes == [Mode.STANDBY, Mode.OPEN]


async def test_another_word_in_a_conversation_is_not_the_name() -> None:
    ear = Ear()
    ear.stt.texts = ["去年メジャービスした歌手を教えて"]
    await ear.hear((1, 1), (1, 0))
    assert ear.heard == ["去年メジャービスした歌手を教えて"]


async def test_stopping_jarvis_takes_no_name() -> None:
    ear = Ear(Mode.STANDBY)
    ear.stt.texts = ["ストップ"]
    await ear.hear((0.8, 1), (1, 0))
    assert ear.heard == []
    ear = Ear(Mode.STANDBY)
    ear.room.audible = True
    ear.stt.texts = ["ストップ"]
    await ear.hear((0.8, 1), (1, 0))
    assert ear.heard == ["ストップ"]


async def test_what_jarvis_waits_for_takes_no_name() -> None:
    ear = Ear(Mode.STANDBY)
    ear.expected = ("あと5分",)
    ear.stt.texts = ["今日は寒いね", "あと5分"]
    await ear.hear((1, 1), (1, 0), (1, 1), (1, 0))
    assert ear.heard == ["あと5分"]
    assert ear.listener.mode is Mode.OPEN
    # But not if JARVIS has said it itself.
    ear = Ear(Mode.STANDBY)
    ear.expected = ("はい",)
    ear.room.audible, ear.room.saying = True, "はい、何でしょうか。"
    ear.stt.texts = ["はい"]
    await ear.hear((1, 1, 1), (1, 0))
    assert ear.heard == []


async def test_two_claps() -> None:
    ear = Ear(Mode.STANDBY)
    ear.stt.texts = ["今何時"]
    await ear.hear((0.5, 0), (0, 2), (1, 1), (1, 0))
    assert ear.claps == 1
    assert ear.modes == [Mode.STANDBY, Mode.OPEN]
    assert ear.heard == ["今何時"]


async def test_a_conversation_ends_when_nobody_speaks() -> None:
    ear = Ear(idle_after=0.05)
    await ear.hear((0.5, 0), pause=0.01)
    assert ear.modes == [Mode.OPEN, Mode.STANDBY]


async def test_a_television_does_not_have_a_conversation() -> None:
    ear = Ear()
    ear.stt.texts, ear.stt.few_words = ["次のニュースです"], "ジャービス今何時"
    await ear.hear(*[(2, 1), (0.7, 0)] * 14, (1, 1), (0.7, 0), (2, 1), (0.7, 0))
    # It takes a while to be sure. Then every request takes the name.
    before, after = ear.heard[:-1], ear.heard[-1]
    assert 5 < len(before) < 13
    assert set(before) == {"次のニュースです"}
    assert after == "今何時"
    assert ear.modes == [Mode.OPEN, Mode.STANDBY, Mode.OPEN, Mode.STANDBY]


async def test_who_never_lets_jarvis_finish_is_no_user() -> None:
    ear = Ear()
    ear.room.audible = True
    ear.stt.texts = ["次のニュースです"]
    await ear.hear(*[(1, 1), (1, 0)] * 8)
    # What comes right after the call counts as the user's in any case.
    assert len(ear.heard) == 1 + 4
    assert ear.modes == [Mode.OPEN, Mode.STANDBY]


async def test_who_nods_all_the_time_is_a_user() -> None:
    ear = Ear()
    ear.room.audible = True
    ear.stt.texts = ["うん"]
    await ear.hear(*[(0.5, 1), (1, 0)] * 8, pause=0.002)
    assert ear.heard == ["うん"] * 8
    assert ear.modes == [Mode.OPEN]


async def test_jarvis_can_be_stopped_in_front_of_a_television() -> None:
    ear = Ear()
    ear.room.audible = True
    ear.stt.texts, ear.stt.few_words = [""], "ストップ"
    await ear.hear(*[(2, 1), (0.7, 0)] * 14, (1, 1), (0.7, 0))
    assert ear.heard == ["ストップ"]
    assert ear.modes == [Mode.OPEN]


async def test_it_does_not_end_while_jarvis_works() -> None:
    ear = Ear(idle_after=0.05)
    ear.busy = True
    await ear.hear((0.5, 0), pause=0.01)
    assert ear.modes == [Mode.OPEN]


# Switched off


async def test_deaf_while_off() -> None:
    ear = Ear(Mode.OFF)
    ear.stt.texts = ["今何時"]
    listening = asyncio.create_task(ear.hear((1, 1), (1, 0), (0, 2)))
    await asyncio.sleep(0.02)
    # The microphone is not even open.
    assert ear.opened == 0
    ear.listener.mode = Mode.STANDBY
    await listening
    assert ear.opened == 1
    assert ear.claps == 1


async def test_switching_off_in_mid_sentence_lets_jarvis_speak_again() -> None:
    ear = Ear()
    ear.room.audible = True
    ear.stt.texts = ["今何時"]
    listening = asyncio.create_task(ear.hear((1, 1), (1, 0), pause=0.005))
    ends = time.monotonic() + 2
    while not ear.room.held and time.monotonic() < ends:
        await asyncio.sleep(0.001)
    assert ear.room.held == 1
    ear.listener.mode = Mode.OFF
    assert ear.room.held == 0
    assert ear.room.volumes[-1] == 1
    await asyncio.sleep(0.05)
    assert ear.heard == []
    listening.cancel()
