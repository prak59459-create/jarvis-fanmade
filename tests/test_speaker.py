import asyncio
from collections.abc import AsyncIterator, Callable

import numpy as np
import pytest

from jarvis.core.calls import Tone
from jarvis.ending import end
from jarvis.voice import speaker as speaking
from jarvis.voice.sound import AudioError, Samples
from jarvis.voice.speaker import Silence, Speaker
from jarvis.voice.tts import VoiceError


class Voice:
    """Turns text into "sound" whose length is the length of the text."""

    def __init__(self) -> None:
        self.texts: dict[int, str] = {}
        self.asked: list[str] = []
        self.broken = False
        # Until this is set, no sound is ready.
        self.slow = asyncio.Event()
        self.slow.set()

    async def synthesize(self, text: str) -> Samples:
        self.asked.append(text)
        await self.slow.wait()
        if self.broken:
            raise VoiceError("no engine")
        sound = np.zeros(len(text), np.float32)
        self.texts[id(sound)] = text
        self.keep = [*getattr(self, "keep", []), sound]
        return sound


class Player:
    def __init__(self, voice: Voice) -> None:
        self.voice = voice
        self.begun: list[str] = []
        self.finished: list[str] = []
        self.loud: list[float] = []
        self.seconds = 0.0
        self.broken = False
        self._stop = asyncio.Event()

    async def play(self, samples: Samples) -> None:
        if self.broken:
            raise AudioError("no loudspeaker")
        text = self.voice.texts.get(id(samples), "♪")
        self.begun.append(text)
        self.loud.append(float(np.abs(samples).max(initial=0)))
        self._stop.clear()
        try:
            await asyncio.wait_for(self._stop.wait(), self.seconds)
        except TimeoutError:
            self.finished.append(text)

    def stop(self) -> None:
        self._stop.set()

    def turn(self, volume: float) -> None:
        pass


class Stage:
    def __init__(self) -> None:
        self.voice = Voice()
        self.player = Player(self.voice)
        self.trouble: list[Exception] = []
        self.speaker = Speaker(self.voice, self.player, self.trouble.append)

    def say(self, *sentences: str, urgent: bool = True) -> None:
        reply = self.speaker.open(urgent=urgent)
        for sentence in sentences:
            reply.feed(sentence)
        reply.close()

    async def quiet(self) -> None:
        async with asyncio.timeout(2):
            while not self.speaker.idle:
                await asyncio.sleep(0.001)


@pytest.fixture
async def stage() -> AsyncIterator[Stage]:
    stage = Stage()
    running = asyncio.create_task(stage.speaker.run())
    yield stage
    running.cancel()


async def test_sentences_in_order(stage: Stage) -> None:
    stage.say("一。", "二。", "三。")
    stage.say("四。")
    await stage.quiet()
    assert stage.player.finished == ["一。", "二。", "三。", "四。"]


async def test_urgent_replies_go_first(stage: Stage) -> None:
    with stage.speaker.hold():
        stage.say("長い答え。", urgent=False)
        stage.say("はい。")
        await asyncio.sleep(0.01)
        assert stage.player.begun == []
        # The sound is made while it waits, so that it can start at once.
        assert sorted(stage.voice.asked) == ["はい。", "長い答え。"]
    await stage.quiet()
    assert stage.player.finished == ["はい。", "長い答え。"]


async def test_a_reply_is_read_while_it_is_still_being_written(stage: Stage) -> None:
    reply = stage.speaker.open(urgent=False)
    reply.feed("最初の文。")
    await asyncio.sleep(0.01)
    assert stage.player.finished == ["最初の文。"]
    assert not stage.speaker.idle
    reply.feed("次の文。")
    reply.close()
    await stage.quiet()
    assert stage.player.finished == ["最初の文。", "次の文。"]


async def test_interrupt_ends_only_what_is_being_read(stage: Stage) -> None:
    stage.player.seconds = 5
    stage.say("一。", "二。")
    stage.say("三。")
    await asyncio.sleep(0.01)
    stage.player.seconds = 0
    assert stage.speaker.interrupt()
    await stage.quiet()
    assert stage.player.begun == ["一。", "三。"]
    assert stage.player.finished == ["三。"]
    assert not stage.speaker.interrupt()


async def test_stop_drops_everything(stage: Stage) -> None:
    stage.player.seconds = 5
    stage.say("一。", "二。")
    stage.say("三。")
    stage.say("四。", urgent=False)
    await asyncio.sleep(0.01)
    stage.speaker.stop()
    await stage.quiet()
    assert stage.player.begun == ["一。"]
    # And it still works afterwards.
    stage.player.seconds = 0
    stage.say("五。")
    await stage.quiet()
    assert stage.player.finished == ["五。"]


@pytest.mark.parametrize("rings", [False, True])
async def test_what_is_being_read_ends_with_the_reading(rings: bool) -> None:
    stage, others = Stage(), asyncio.all_tasks()
    reading = asyncio.create_task(stage.speaker.run())
    stage.voice.slow.clear()
    if rings:
        stage.speaker.ring(Tone.TIMER, lambda: "まだ声になっていない文。")
    else:
        stage.say("まだ声になっていない文。")
    await asyncio.sleep(0.01)
    assert stage.voice.asked
    await end(reading)
    await asyncio.sleep(0)
    assert asyncio.all_tasks() == others


async def test_stop_with_many_sentences_ready(stage: Stage) -> None:
    stage.player.seconds = 5
    stage.say(*[f"文{n}。" for n in range(20)])
    await asyncio.sleep(0.02)
    stage.speaker.stop()
    await stage.quiet()
    assert stage.player.begun == ["文0。"]


async def test_audible(stage: Stage) -> None:
    stage.player.seconds = 0.05
    assert not stage.speaker.audible
    stage.say("一。")
    await asyncio.sleep(0.02)
    assert stage.speaker.audible
    await stage.quiet()
    # The room still echoes.
    assert stage.speaker.audible
    await asyncio.sleep(0.35)
    assert not stage.speaker.audible


async def test_trouble_is_reported_and_passes(stage: Stage) -> None:
    stage.voice.broken = True
    stage.say("一。")
    await stage.quiet()
    stage.voice.broken, stage.player.broken = False, True
    stage.say("二。")
    await stage.quiet()
    stage.player.broken = False
    stage.say("三。")
    await stage.quiet()
    assert [str(e) for e in stage.trouble] == ["no engine", "no loudspeaker"]
    assert stage.player.finished == ["三。"]


async def test_on_start_comes_with_the_first_sound(stage: Stage) -> None:
    started: list[int] = []
    with stage.speaker.hold():
        reply = stage.speaker.open(urgent=True, on_start=lambda: started.append(len(stage.player.begun)))
        reply.feed("一。")
        reply.feed("二。")
        reply.close()
        await asyncio.sleep(0.01)
        assert started == []
    await stage.quiet()
    assert started == [0]


# Bells


def text(said: str) -> Callable[[], str]:
    return lambda: said


async def test_a_bell_rings_until_somebody_comes(stage: Stage) -> None:
    stage.player.seconds = 0.005
    bell = stage.speaker.ring(Tone.TIMER, text("時間です。"))
    while len(stage.player.begun) < 6:
        await asyncio.sleep(0.001)
    assert stage.speaker.talking and not bell.over.is_set()
    bell.stop()
    await stage.quiet()
    assert bell.over.is_set()
    assert stage.player.begun[:6] == ["♪", "時間です。", "♪", "♪", "時間です。", "♪"]
    assert len(stage.player.begun) <= 7


async def test_a_bell_ends_by_itself(stage: Stage, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(speaking, "_RINGS", {Tone.TIMER: 0.03})
    stage.player.seconds = 0.005
    bell = stage.speaker.ring(Tone.TIMER, text("時間です。"))
    async with asyncio.timeout(2):
        await bell.over.wait()
    await stage.quiet()
    assert 3 <= len(stage.player.finished) <= 7


async def test_a_note_rings_once(stage: Stage) -> None:
    bell = stage.speaker.ring(Tone.NOTE, text("薬を飲む時間です。"))
    async with asyncio.timeout(2):
        await bell.over.wait()
    assert stage.player.finished == ["♪", "薬を飲む時間です。"]


async def test_a_bell_rings_in_the_middle_of_a_reply(stage: Stage) -> None:
    stage.player.seconds = 0.01
    stage.say("一。", "二。", "三。")
    while not stage.player.begun:
        await asyncio.sleep(0.001)
    bell = stage.speaker.ring(Tone.TIMER, text("時間です。"))
    while "時間です。" not in stage.player.begun:
        await asyncio.sleep(0.001)
    assert stage.player.begun == ["一。", "♪", "時間です。"]
    bell.stop()
    await stage.quiet()
    # Nothing of the reply is lost.
    assert [text for text in stage.player.finished if text in "一。二。三。"] == ["一。", "二。", "三。"]


async def test_a_bell_does_not_wait_for_a_slow_reply(stage: Stage) -> None:
    reply = stage.speaker.open(urgent=False)
    reply.feed("考えています。")
    await asyncio.sleep(0.01)
    bell = stage.speaker.ring(Tone.NOTE, text("薬を飲む時間です。"))
    async with asyncio.timeout(2):
        await bell.over.wait()
    reply.feed("答えです。")
    reply.close()
    await stage.quiet()
    assert stage.player.finished == ["考えています。", "♪", "薬を飲む時間です。", "答えです。"]


async def test_whoever_has_stopped_the_bell_can_still_end_the_reply(stage: Stage) -> None:
    stage.player.seconds = 0.01
    stage.say("一。", "二。", "三。")
    while not stage.player.begun:
        await asyncio.sleep(0.001)
    bell = stage.speaker.ring(Tone.TIMER, text("時間です。"))
    while "♪" not in stage.player.begun:
        await asyncio.sleep(0.001)
    bell.stop()
    assert stage.speaker.interrupt()
    assert not stage.speaker.interrupt()
    await stage.quiet()
    assert stage.player.begun == ["一。", "♪"]


async def test_a_bell_is_stopped_while_its_words_are_still_being_made(stage: Stage) -> None:
    made = asyncio.Event()
    stage.voice.slow = made
    bell = stage.speaker.ring(Tone.TIMER, text("時間です。"))
    while stage.player.finished != ["♪"]:
        await asyncio.sleep(0.001)
    await asyncio.sleep(0.005)
    bell.stop()
    await stage.quiet()
    # JARVIS can still talk.
    made.set()
    stage.say("はい。")
    await stage.quiet()
    assert stage.player.finished == ["♪", "はい。"]


async def test_a_bell_tells_what_is_true_at_the_moment(stage: Stage) -> None:
    times = iter(["7時です。", "7時1分です。", "7時2分です。"])
    stage.player.seconds = 0.002
    bell = stage.speaker.ring(Tone.ALARM, lambda: next(times))
    while "7時1分です。" not in stage.player.begun:
        await asyncio.sleep(0.001)
    bell.stop()
    await stage.quiet()
    assert [said for said in stage.player.begun if said != "♪"] == ["7時です。", "7時1分です。"]


async def test_nothing_rings_while_the_user_talks(stage: Stage) -> None:
    with stage.speaker.hold():
        bell = stage.speaker.ring(Tone.NOTE, text("薬を飲む時間です。"))
        await asyncio.sleep(0.01)
        assert stage.player.begun == [] and not stage.speaker.idle
    async with asyncio.timeout(2):
        await bell.over.wait()


async def test_a_bell_that_has_not_rung_yet_is_stopped(stage: Stage) -> None:
    with stage.speaker.hold():
        stage.speaker.ring(Tone.TIMER, text("一つ目。")).stop()
        stage.speaker.ring(Tone.TIMER, text("二つ目。"))
        stage.speaker.stop()
    await stage.quiet()
    assert stage.player.begun == []


async def test_an_alarm_begins_softly(stage: Stage, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(speaking, "_LOUDEST_AFTER", 0.05)
    stage.player.seconds = 0.01
    bell = stage.speaker.ring(Tone.ALARM, text("7時です。"))
    while len(stage.player.begun) < 10:
        await asyncio.sleep(0.001)
    bell.stop()
    rings = [loud for text, loud in zip(stage.player.begun, stage.player.loud, strict=True) if text == "♪"]
    assert rings[0] < 0.3 * rings[-1]
    assert rings == sorted(rings)


async def test_it_rings_without_a_voice_too(stage: Stage) -> None:
    stage.voice.broken = True
    bell = stage.speaker.ring(Tone.NOTE, text("薬を飲む時間です。"))
    async with asyncio.timeout(2):
        await bell.over.wait()
    assert set(stage.player.finished) == {"♪"} and len(stage.trouble) == 1


async def test_a_reply_can_begin_with_a_sound(stage: Stage) -> None:
    reply = stage.speaker.open(urgent=True, tone=Tone.NOTE)
    reply.feed("消しました。")
    reply.close()
    await stage.quiet()
    assert stage.player.finished == ["♪", "消しました。"]


async def test_where_replies_are_only_shown_it_still_rings(monkeypatch: pytest.MonkeyPatch) -> None:
    played: list[Tone | None] = []
    monkeypatch.setattr(speaking, "_play", played.append)
    monkeypatch.setattr(speaking, "SPEAKER_RATE", 10_000_000)
    bell = Silence().ring(Tone.TIMER, text("時間です。"))
    while len(played) < 3:
        await asyncio.sleep(0.001)
    bell.stop()
    assert bell.over.is_set()
    assert set(played[:-1]) == {Tone.TIMER} and played[-1] is None
    once = Silence().ring(Tone.NOTE, text("薬を飲む時間です。"))
    async with asyncio.timeout(2):
        await once.over.wait()
    assert played[-2:] == [None, Tone.NOTE]
    Silence().open(urgent=True, tone=Tone.NOTE)
    assert played[-3:] == [None, Tone.NOTE, Tone.NOTE]
