"""What was set for later is done when its time has come, or when what it waits for has happened."""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from an_evening import NOW, Evening

from jarvis.core.calls import Calls, Tone
from jarvis.core.events import EventBus
from jarvis.pc.wake import Waker
from jarvis.routines import runner as running
from jarvis.routines.rules import Kind, Rule
from jarvis.routines.runner import Runner
from jarvis.routines.times import Every, Interval, Once


class Ringing:
    def __init__(self) -> None:
        self.over = asyncio.Event()

    def stop(self) -> None:
        self.over.set()


class Core:
    """Calls, tells and does only for show."""

    def __init__(self) -> None:
        self.calls = Calls(self._ring, EventBus())
        self.told: list[str] = []
        self.done: list[tuple[str, str, str]] = []
        self.rang: list[tuple[Tone, str]] = []
        self.fails = False

    def _ring(self, tone: Tone, text: Callable[[], str]) -> Ringing:
        self.rang.append((tone, text()))
        return Ringing()

    def announce(self, text: str, tone: Tone | None = None) -> None:
        assert tone is Tone.NOTE
        self.told.append(text)

    async def carry_out(self, wish: str, *, agreed: str = "", because: str = "") -> None:
        if self.fails:
            raise RuntimeError("no idea")
        self.done.append((wish, agreed, because))


class Waking(Waker):
    """The computer, as far as its sleep is concerned."""

    def __init__(self) -> None:
        self.at: datetime | None = None
        self.awake = False

    def wake_at(self, at: datetime | None) -> None:
        self.at = at

    def stay_awake(self, now: bool) -> None:
        self.awake = now

    def close(self) -> None:
        self.awake = False


class Night(Evening):
    """The evening goes on, and what was set for later gets its turn."""

    def __init__(self, folder: Path) -> None:
        super().__init__(folder)
        self.core = Core()
        self.waker = Waking()
        self.idle = 0.0
        self.louder = 0
        self.runner = self.another_runner()

    def another_runner(self) -> Runner:
        made = Runner(
            *(self.rules, self.world, self.core),
            waker=self.waker,
            loud=self._loud,
            idle=lambda: self.idle,
            now=lambda: self.now,
        )
        self.rules._changed = made.stir
        return made

    @asynccontextmanager
    async def _loud(self) -> AsyncIterator[None]:
        self.louder += 1
        yield

    async def says(self, text: str, *, agreed: bool = False) -> str:
        said = await super().says(text, agreed=agreed)
        await self.goes_on()
        return said

    async def hears(self, text: str) -> None:
        """Somebody answers who is being called."""
        assert self.core.calls.take(text)
        await self.goes_on()

    async def later(self, **time: float) -> None:
        """So much time passes."""
        self.now += timedelta(**time)
        await self.goes_on()

    async def goes_on(self) -> None:
        """The runner has its turn."""
        self.runner.stir()
        for _ in range(12):
            await asyncio.sleep(0)

    async def becomes(self, **states: str) -> None:
        self.world.becomes(**states)
        await self.goes_on()


@pytest.fixture
async def night(home: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Night]:
    monkeypatch.setattr(running, "_SETTLES", 0)
    night = Night(home)
    going_on = asyncio.create_task(night.runner.run())
    await night.goes_on()
    yield night
    assert not going_on.done(), going_on
    going_on.cancel()


# By the clock


async def test_a_timer_rings_when_it_is_over(night: Night) -> None:
    await night.says("パスタのタイマーを8分で")
    await night.later(minutes=7, seconds=59)
    assert night.core.rang == []
    await night.later(seconds=1)
    assert night.core.rang == [(Tone.TIMER, "「パスタ」のタイマーです。8分経ちました。")]
    assert night.rules.all == [] and night.louder == 1
    await night.hears("止めて")
    assert not night.core.calls.now and night.rules.all == []


async def test_it_does_not_have_to_be_woken(night: Night, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nobody tells the runner that time has passed."""
    monkeypatch.setattr(running, "_LOOKS", 0.01)
    night.rules.add(Rule(Kind.TIMER, Once(NOW, 180), due=NOW + timedelta(minutes=3)))
    await asyncio.sleep(0.02)
    assert night.core.rang == []
    night.now += timedelta(minutes=3)
    await asyncio.sleep(0.05)
    assert night.core.rang == [(Tone.TIMER, "3分経ちました。")]


async def test_again_in_five_minutes(night: Night) -> None:
    await night.says("明日の朝7時に起こして")
    await night.later(hours=15, minutes=40)
    assert night.core.rang == [(Tone.ALARM, "おはようございます。7時です。")]
    await night.hears("あと5分")
    assert night.rule.due == datetime(2027, 1, 7, 7, 5)
    await night.later(minutes=5)
    assert night.core.rang[-1] == (Tone.ALARM, "おはようございます。7時5分です。")


async def test_what_rings_every_day_is_not_changed_by_sleeping_on(night: Night) -> None:
    await night.says("平日の7時に起こして")
    every_day = night.rule
    await night.later(hours=15, minutes=40)
    await night.hears("あと10分")
    once, daily = night.rules.all
    assert once.due == datetime(2027, 1, 7, 7, 10) and not once.repeats and once.id != daily.id
    assert daily == replace(every_day, due=datetime(2027, 1, 8, 7), last=datetime(2027, 1, 7, 7))


async def test_a_reminder_is_told(night: Night) -> None:
    await night.says("10分後に薬を飲むように言って")
    await night.later(minutes=10)
    assert night.core.rang == [(Tone.NOTE, "薬を飲む時間です。")]
    # That is no reason to turn up the volume.
    assert night.louder == 0
    await night.hears("あと10分")
    assert (night.rule.kind, night.rule.text) == (Kind.REMINDER, "薬を飲む")


async def test_one_call_after_the_other(night: Night) -> None:
    await night.says("3分タイマー")
    await night.says("パスタのタイマーを3分で")
    await night.later(minutes=3)
    assert len(night.core.rang) == 1
    await night.hears("止めて")
    assert [text for _, text in night.core.rang] == [
        "3分経ちました。",
        "「パスタ」のタイマーです。3分経ちました。",
    ]


async def test_something_is_done_at_its_time(night: Night) -> None:
    await night.says("22時にリビングの電気を消して")
    await night.later(hours=6, minutes=40)
    assert night.core.done == [("リビングの電気を消して", "", "予約の時間です。")]
    assert night.rules.all == []


async def test_what_was_agreed_to_is_known_when_it_is_time(night: Night) -> None:
    due = NOW + timedelta(hours=1)
    rule = Rule(Kind.TASK, Once(due), "シャットダウンして", deed="シャットダウンする", agreed=True, due=due)
    night.rules.add(rule)
    await night.later(hours=1)
    assert night.core.done == [("シャットダウンして", "シャットダウンする", "予約の時間です。")]


async def test_every_half_hour(night: Night) -> None:
    await night.says("30分ごとに水を飲むように教えて")
    await night.later(minutes=30)
    await night.later(minutes=30)
    # It comes again, so nobody is called for it.
    assert night.core.told == ["水を飲む時間です。"] * 2 and night.core.rang == []
    assert night.rule.due == NOW + timedelta(minutes=90)


async def test_at_night_nobody_has_to_drink(night: Night) -> None:
    await night.says("30分ごとに水を飲むように教えて")
    night.idle = 3600
    night.now = datetime(2027, 1, 7, 2, 0)
    night.rules.put(replace(night.rule, due=night.now))
    await night.goes_on()
    assert night.core.told == []
    assert night.rule.due == night.now + timedelta(minutes=30)
    # Unless they sit at the computer.
    night.idle = 60
    await night.later(minutes=30)
    assert len(night.core.told) == 1


async def test_what_is_paused_does_nothing(night: Night) -> None:
    await night.says("毎日16時に薬を飲むように教えて")
    night.rules.put(replace(night.rule, active=False))
    await night.later(hours=1)
    assert not night.core.rang and not night.core.told


async def test_what_was_slept_through_is_told(night: Night) -> None:
    await night.says("16時に薬を飲むように教えて")
    await night.says("17時に起こして")
    await night.says("毎日15時半に電気を消して")
    await night.says("毎日17時に水をやるように教えて")
    await night.later(hours=4)
    assert not night.core.rang and not night.core.done
    (told,) = night.core.told
    assert "16時の「薬を飲む」" in told and "17時のアラーム" in told and "「水をやる」" in told
    assert "電気" not in told
    assert all(rule.repeats and rule.due and rule.due > night.now for rule in night.rules.all)


async def test_what_is_only_a_little_late_is_still_done(night: Night) -> None:
    await night.says("16時に電気を消して")
    await night.later(minutes=44)
    assert len(night.core.done) == 1 and night.core.told == []


async def test_what_fails_does_not_stop_the_rest(night: Night, caplog: pytest.LogCaptureFixture) -> None:
    night.core.fails = True
    await night.says("16時に電気を消して")
    await night.says("17時に電気を消して")
    with caplog.at_level(logging.CRITICAL):
        await night.later(minutes=40)
    night.core.fails = False
    await night.later(hours=1)
    assert len(night.core.done) == 1


# By what happens


async def test_something_happens(night: Night) -> None:
    await night.says("玄関のドアが開いたら教えて")
    await night.goes_on()
    assert night.core.rang == []
    await night.becomes(binary_sensor__door="on")
    assert night.core.rang == [(Tone.NOTE, "玄関のドアが開きました。")]
    assert night.rules.all == []


async def test_something_happens_again_and_again(night: Night) -> None:
    await night.says("玄関のドアが開くたびに教えて")
    for _ in range(3):
        await night.becomes(binary_sensor__door="on")
        await night.later(seconds=5)
        await night.becomes(binary_sensor__door="off")
        await night.later(minutes=1)
    assert night.core.told == ["玄関のドアが開きました。"] * 3 and night.core.rang == []
    assert night.rule.last == NOW + timedelta(seconds=130)


async def test_a_door_that_does_not_come_to_rest_counts_once(night: Night) -> None:
    await night.says("玄関のドアが開くたびに教えて")
    for _ in range(3):
        await night.becomes(binary_sensor__door="on")
        await night.becomes(binary_sensor__door="off")
        await night.later(seconds=2)
    assert len(night.core.told) == 1


async def test_then_something_is_done(night: Night) -> None:
    await night.says("玄関のドアが開いたら電気をつけて")
    await night.becomes(binary_sensor__door="on")
    assert night.core.done == [("リビングの電気をつけて", "", "玄関のドアが開きました。")]


async def test_what_is_so_already_is_nothing_new(night: Night) -> None:
    await night.becomes(binary_sensor__door="on")
    await night.says("玄関のドアが開いたら教えて")
    await night.later(minutes=5)
    assert night.core.rang == []
    await night.becomes(binary_sensor__door="off")
    await night.becomes(binary_sensor__door="on")
    assert len(night.core.rang) == 1


async def test_while_the_home_is_out_of_sight_nothing_happens(night: Night) -> None:
    await night.says("玄関のドアが開くたびに教えて")
    house, night.world.house = night.world.house, None
    # JARVIS starts anew, and does not see the home at first.
    night.runner = night.another_runner()
    another = asyncio.create_task(night.runner.run())
    await night.goes_on()
    night.world.house = house
    await night.becomes(binary_sensor__door="on")
    assert night.core.told == [], "it may have been open for hours"
    # Out of sight later, it may have been opened meanwhile.
    await night.becomes(binary_sensor__door="off")
    night.world.house = None
    await night.later(minutes=1)
    night.world.house = house
    await night.becomes(binary_sensor__door="on")
    assert len(night.core.told) == 1
    another.cancel()


async def test_over_the_line(night: Night) -> None:
    # It has 22.5 degrees.
    await night.says("リビングの温度が25度を超えたら毎回教えて")
    await night.becomes(sensor__living_temperature="25.2")
    assert night.core.told == ["リビングの温度が25度を超えました。今は25.2度です。"]
    # A little up and down around the line is no news.
    await night.later(minutes=1)
    await night.becomes(sensor__living_temperature="24.8")
    await night.becomes(sensor__living_temperature="25.1")
    assert len(night.core.told) == 1
    await night.becomes(sensor__living_temperature="24")
    await night.becomes(sensor__living_temperature="25.1")
    assert len(night.core.told) == 2


async def test_over_the_line_already(night: Night) -> None:
    await night.says("リビングの温度が20度を超えたら毎回教えて")
    await night.goes_on()
    assert len(night.core.told) == 1
    # With the next start that is known.
    night.runner = night.another_runner()
    another = asyncio.create_task(night.runner.run())
    await night.later(minutes=1)
    assert len(night.core.told) == 1
    another.cancel()


async def test_it_has_to_stay_so(night: Night) -> None:
    await night.says("寝室の窓が10分開けっぱなしなら教えて")
    await night.becomes(binary_sensor__window="on")
    await night.later(minutes=6)
    await night.becomes(binary_sensor__window="off")
    await night.becomes(binary_sensor__window="on")
    await night.later(minutes=6)
    assert night.core.rang == []
    await night.later(minutes=4)
    assert len(night.core.rang) == 1


async def test_it_wakes_up_for_what_has_to_stay_so(night: Night) -> None:
    await night.says("寝室の窓が10分開けっぱなしなら教えて")
    await night.becomes(binary_sensor__window="on")
    assert night.runner._pause(night.now + timedelta(seconds=597)) == pytest.approx(3)


async def test_a_machine_has_to_work_before_it_can_be_done(night: Night) -> None:
    night.world.becomes(sensor__washer="0.5")
    await night.says("洗濯機が止まったら教えて")
    await night.later(minutes=10)
    assert night.core.rang == []
    await night.becomes(sensor__washer="350")
    await night.later(minutes=40)
    await night.becomes(sensor__washer="1.2")
    await night.later(minutes=1)
    assert night.core.rang == []
    await night.later(minutes=1)
    assert night.core.rang == [(Tone.NOTE, "洗濯機が止まりました。")]


async def test_only_at_night(night: Night) -> None:
    await night.says("夜に玄関のドアが開いたら毎回教えて")
    await night.becomes(binary_sensor__door="on")
    await night.later(hours=5)
    # It was opened in the afternoon.
    assert night.core.told == []
    await night.becomes(binary_sensor__door="off")
    await night.becomes(binary_sensor__door="on")
    assert len(night.core.told) == 1


async def test_too_warm_at_night(night: Night) -> None:
    await night.says("夜にリビングの温度が20度を超えたら毎回教えて")
    await night.goes_on()
    assert night.core.told == []
    # It was too warm already when the night began.
    await night.later(hours=3)
    assert len(night.core.told) == 1
    await night.later(minutes=10)
    assert len(night.core.told) == 1


async def test_ten_minutes_after_it_has_happened(night: Night) -> None:
    await night.says("玄関のドアが閉まったら10分後に電気を消して")
    await night.becomes(binary_sensor__door="on")
    await night.becomes(binary_sensor__door="off")
    assert night.core.done == []
    # That can still be seen, and taken back.
    assert night.rule.due == night.now + timedelta(minutes=10)
    await night.later(minutes=10)
    assert [wish for wish, *_ in night.core.done] == ["リビングの電気を消して"] and night.rules.all == []


async def test_an_app_is_opened(night: Night) -> None:
    await night.says("Steamを開いたら教えて")
    await night.goes_on()
    assert night.runner._pause(night.now) == running._LOOKS_FOR_APPS
    night.world.open.add("Steam")
    await night.goes_on()
    assert night.core.rang == [(Tone.NOTE, "Steamが開きました。")]
    assert night.runner._pause(night.now) == running._LOOKS


async def test_jarvis_has_started(night: Night) -> None:
    await night.says("パソコンがついたら毎回電気をつけて")
    await night.goes_on()
    assert night.core.done == []
    night.runner = night.another_runner()
    another = asyncio.create_task(night.runner.run())
    await night.goes_on()
    await night.goes_on()
    assert [wish for wish, *_ in night.core.done] == ["リビングの電気をつけて"]
    another.cancel()


async def test_who_wants_to_hear_of_it_later(night: Night) -> None:
    await night.says("洗濯機が止まったら教えて")
    await night.becomes(sensor__washer="350")
    await night.becomes(sensor__washer="1")
    await night.later(minutes=2)
    await night.hears("あと10分")
    await night.later(minutes=10)
    assert night.core.rang[-1] == (Tone.NOTE, "洗濯機が止まりました。")


# The sleep of the computer


async def test_the_computer_wakes_in_time(night: Night) -> None:
    await night.says("30分ごとに水を飲むように教えて")
    assert night.waker.at is None, "nobody is woken for that"
    await night.says("明日の朝7時に起こして")
    await night.goes_on()
    assert night.waker.at == datetime(2027, 1, 7, 6, 59, 40) and not night.waker.awake
    night.now = datetime(2027, 1, 7, 6, 59, 41)
    night.rules.put(replace(night.rules.all[0], due=night.now + timedelta(minutes=30)))
    await night.goes_on()
    assert night.waker.awake and night.waker.at is None
    await night.later(seconds=19)
    # As long as it rings, it does not fall asleep again.
    assert night.core.calls.now and night.waker.awake
    await night.hears("止めて")
    assert not night.waker.awake


def test_times_that_come_again() -> None:
    assert Rule(Kind.ALARM, Every(7)).repeats and Rule(Kind.REMINDER, Interval(60)).repeats
