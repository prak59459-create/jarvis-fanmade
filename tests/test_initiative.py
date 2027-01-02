"""JARVIS speaks by itself when something is worth a word, and at a good moment."""

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from an_evening import NOW, Evening

from jarvis.agenda import Appointment
from jarvis.config import SuggestConfig
from jarvis.core.calls import Calls, Tone
from jarvis.core.events import Aside, Event, EventBus, Outcome, Panel, Talking, UserSaid
from jarvis.core.hands import Deed, Done, Leave
from jarvis.initiative import initiative as speaking
from jarvis.initiative.eyes import Eyes
from jarvis.initiative.initiative import ALWAYS, Initiative
from jarvis.initiative.status import Status
from jarvis.initiative.wishes import Wishes
from jarvis.pc.presence import Stage

GARAGE, DOOR = "ガレージが、しばらく開いたままです。", "玄関ドアが、しばらく開いたままです。"


class Ringing:
    def __init__(self) -> None:
        self.over = asyncio.Event()

    def stop(self) -> None:
        self.over.set()


class Core:
    """Speaks and asks only for show."""

    def __init__(self) -> None:
        self.calls = Calls(self._ring, EventBus())
        self.asks = False
        self.told: list[str] = []
        self.tones: list[Tone | None] = []
        self.rang: list[str] = []
        # What the user says to an offer: yes, no, or nothing at all
        self.answer: bool | None = None

    def _ring(self, tone: Tone, text: Callable[[], str]) -> Ringing:
        assert tone is Tone.ALARM
        self.rang.append(text())
        return Ringing()

    async def suggest(
        self, text: str, deed: Deed | None = None, *, tone: Tone | None = Tone.NOTE, outside: bool = False
    ) -> bool | None:
        self.told.append(text + (deed.question if deed else ""))
        self.tones.append(tone)
        if deed and self.answer:
            self.told.append((await deed.do()).said)
        return self.answer if deed else None


class User:
    """Somebody at the computer, or not."""

    def __init__(self) -> None:
        self.away = 0.0
        self.on_stage = Stage.FREE
        self.in_call = False

    def idle(self) -> float:
        return self.away

    def stage(self) -> tuple[Stage, int]:
        return self.on_stage, 0

    def others_listen(self) -> bool:
        return self.in_call


class Day(Evening):
    """The afternoon goes on, and JARVIS looks around now and then."""

    def __init__(self, folder: Path) -> None:
        super().__init__(folder)
        # In the stand-in home the window in the bedroom is open.
        self.world.becomes(binary_sensor__window="off")
        self.core, self.user, self.bus = Core(), User(), EventBus()
        self.shown: list[Event] = []
        self.bus.subscribe(self.shown.append)
        self.computer: Any = None
        self.knows_the_place = False
        self.works = False
        self.louder = 0
        self.initiative = self.another()

    def another(self, **so: Any) -> Initiative:
        eyes = Eyes(
            lambda: self.home,
            *(self.sky, self.plans, self.computer),
            knows_the_place=lambda: self.knows_the_place,
        )
        made = Initiative(
            *(self.store, self.bus, SuggestConfig(**so), self.gateway, self.routines, eyes),
            name=lambda: "太郎さん",
            working=lambda: self.works,
            loud=self._loud,
            user=self.user,
            now=lambda: self.now,
        )
        made._core = self.core
        status = Status(lambda: (), lambda: (), made.report)
        self.gateway.parts = [part for part in self.gateway.parts if not isinstance(part, Wishes)]
        self.gateway.parts.insert(0, Wishes(made, status))
        self.initiative = made
        return made

    @asynccontextmanager
    async def _loud(self) -> AsyncIterator[None]:
        self.louder += 1
        yield

    async def looks(self) -> list[str]:
        """What JARVIS says when it looks around once more."""
        told = len(self.core.told)
        await self.initiative._look_around()
        await self.settles()
        return self.core.told[told:]

    async def settles(self) -> None:
        for _ in range(8):
            await asyncio.sleep(0)

    async def later(self, **time: float) -> list[str]:
        """The same after so much time."""
        self.now += timedelta(**time)
        return await self.looks()

    async def becomes(self, **states: str) -> list[str]:
        self.world.becomes(**states)
        return await self.looks()

    async def user_says(self, text: str) -> list[str]:
        """It is heard, and answered by somebody else. What does JARVIS add to that?"""
        told = len(self.core.told)
        self.bus.publish(UserSaid(1, text, True))
        for _ in range(50):
            await asyncio.sleep(0.001)
        return self.core.told[told:]

    @property
    def read(self) -> list[str]:
        return [event.text for event in self.shown if isinstance(event, Aside)]


@pytest.fixture
async def day(home: Path, monkeypatch: pytest.MonkeyPatch) -> Day:
    for wait in ("_SETTLES", "_CALM", "_AFTER_THE_REPLY", "_UNTIL_ALL_IS_DONE"):
        monkeypatch.setattr(speaking, wait, 0)
    return Day(home)


# What has been left open


async def test_what_has_been_left_open(day: Day) -> None:
    assert await day.becomes(cover__garage="open") == []
    assert await day.later(minutes=9) == []
    assert await day.later(minutes=1) == [f"{GARAGE}閉めましょうか。"]
    assert day.core.tones == [Tone.NOTE]
    # Once is enough.
    assert await day.later(minutes=90) == []
    assert await day.later(minutes=90) == [f"{GARAGE}閉めましょうか。"]
    assert day.link.told == []


async def test_it_counts_anew_if_it_was_shut_meanwhile(day: Day) -> None:
    await day.becomes(cover__garage="open")
    day.now += timedelta(minutes=9)
    await day.becomes(cover__garage="closed")
    await day.becomes(cover__garage="open")
    assert await day.later(minutes=9) == []


async def test_a_yes_is_enough(day: Day) -> None:
    day.core.answer = True
    await day.becomes(cover__garage="open")
    assert await day.later(minutes=10) == [f"{GARAGE}閉めましょうか。", "ガレージを閉めます。"]
    assert day.link.told == ["cover.close_cover cover.garage"]


async def test_who_says_no_is_not_asked_again_so_soon(day: Day) -> None:
    day.another(subjects=("home",))
    day.core.answer = False
    await day.becomes(cover__garage="open")
    assert await day.later(minutes=10)
    # The quiet hours are over at 7.
    for hours in (3, 3, 3):
        assert await day.later(hours=hours) == []
    assert await day.later(hours=9) == [f"{GARAGE}閉めましょうか。"]


async def test_what_may_not_be_done_is_not_offered(day: Day) -> None:
    day.allowed["home"] = Leave.REFUSED
    await day.becomes(cover__garage="open")
    assert await day.later(minutes=10) == [GARAGE]


async def test_what_the_user_has_had_enough_of(day: Day) -> None:
    day.another(subjects=("home",))
    await day.becomes(cover__garage="open")
    assert await day.later(minutes=10)
    deed = day.deed("もう言わないで")
    assert deed
    done = await deed.do()
    assert done.said == "わかりました。これについては、もう言いません。"
    assert await day.later(hours=18) == []
    (refused,) = day.initiative.told.refused
    assert (refused.about, refused.said) == ("left open cover.garage", GARAGE)
    # Everything else is still told,
    await day.becomes(binary_sensor__door="on")
    assert await day.later(minutes=10) == [DOOR]
    # and it can be had back.
    day.initiative.told.allow_again("left open cover.garage")
    assert await day.later(minutes=30) == [f"{GARAGE}閉めましょうか。"]


def on_the_screens(day: Day) -> Mapping[str, Any]:
    (*_, latest) = [e.content for e in day.shown if isinstance(e, Panel) and e.name == "suggest"]
    return latest


async def test_the_screens_know_when_it_is_silent(day: Day) -> None:
    day.initiative.show()
    assert on_the_screens(day) == {"quiet": False, "until": None, "refused": []}
    assert day.initiative.next_morning == datetime(2027, 1, 7, 7)
    day.initiative.hush(day.initiative.next_morning)
    assert on_the_screens(day) == {
        "quiet": True,
        "until": datetime(2027, 1, 7, 7).timestamp(),
        "refused": [],
    }
    # The time is over, and nobody has said a word.
    await day.later(hours=15)
    assert on_the_screens(day)["quiet"]
    await day.later(hours=1)
    assert not on_the_screens(day)["quiet"]
    day.initiative.hush(ALWAYS)
    assert (on_the_screens(day)["quiet"], on_the_screens(day)["until"]) == (True, None)


async def test_what_is_not_told_again_is_on_the_screens(day: Day) -> None:
    day.another(subjects=("home",))
    await day.becomes(cover__garage="open")
    assert await day.later(minutes=10)
    deed = day.deed("もう言わないで")
    assert deed
    await deed.do()
    assert on_the_screens(day)["refused"] == [{"about": "left open cover.garage", "text": GARAGE}]
    day.initiative.allow_again("left open cover.garage")
    assert on_the_screens(day)["refused"] == []


async def test_the_next_morning_comes_when_the_quiet_hours_are_over(day: Day) -> None:
    day.another(quiet_to=5)
    day.now = datetime(2027, 1, 7, 3, 30)
    assert day.initiative.next_morning == datetime(2027, 1, 7, 5)
    day.another(quiet_to=0)
    assert day.initiative.next_morning == datetime(2027, 1, 8, 1)


# A good moment


async def test_it_waits_for_a_good_moment(day: Day) -> None:
    await day.becomes(cover__garage="open")
    day.user.away = 1800
    assert await day.later(minutes=10) == []
    day.user.away = 0
    day.user.on_stage = Stage.GAME
    assert await day.later(minutes=10) == []
    day.user.on_stage = Stage.FREE
    day.user.in_call = True
    assert await day.later(minutes=10) == []
    day.user.in_call = False
    day.bus.publish(Talking(True))
    assert await day.looks() == []
    day.bus.publish(Talking(False))
    day.works = True
    assert await day.looks() == []
    day.works = False
    day.core.asks = True
    assert await day.looks() == []
    day.core.asks = False
    assert await day.looks()


async def test_it_does_not_talk_all_the_time(day: Day) -> None:
    day.another(most=2, subjects=("home",))
    await day.becomes(cover__garage="open", binary_sensor__door="on")
    assert await day.later(minutes=10) == [DOOR]
    assert await day.later(minutes=10) == []
    assert await day.later(minutes=10) == [f"{GARAGE}閉めましょうか。"]
    # That was enough for today.
    assert await day.later(hours=3) == []
    assert await day.later(hours=14) == [DOOR]


async def test_only_what_the_user_wants_to_hear_of(day: Day) -> None:
    day.another(subjects=("danger",))
    await day.becomes(cover__garage="open")
    assert await day.later(minutes=10) == []


async def test_to_be_left_in_peace(day: Day) -> None:
    day.another(subjects=("home",))
    await day.becomes(cover__garage="open")
    assert await day.says("話しかけないで") == "わかりました。2時間は、こちらからは話しかけません。"
    assert await day.later(minutes=90) == []
    assert await day.later(minutes=31) == [f"{GARAGE}閉めましょうか。"]
    await day.says("もう話しかけないで")
    assert await day.later(hours=17) == []
    await day.says("話しかけていいよ")
    assert await day.looks() == [f"{GARAGE}閉めましょうか。"]


async def test_one_question_at_a_time(day: Day) -> None:
    answered = asyncio.Event()

    async def suggest(text: str, deed: Deed | None = None, **so: Any) -> bool | None:
        day.core.told.append(text)
        await answered.wait()
        return None

    day.core.suggest = suggest  # type: ignore[method-assign]
    await day.becomes(cover__garage="open", binary_sensor__door="on")
    assert await day.later(minutes=10) == [DOOR]
    assert await day.later(minutes=30) == []
    answered.set()
    await day.settles()
    assert await day.looks() == [GARAGE]


# Rain, and plans


async def test_it_begins_to_rain(day: Day) -> None:
    await day.becomes(binary_sensor__window="on")
    assert day.core.told == []
    now = day.sky.now
    assert now
    day.sky.now = type(now)(now.place, 61, now.temperature, now.today, now.tomorrow)
    assert await day.looks() == ["雨が降っています。寝室の窓が開いています。"]
    assert await day.later(minutes=30) == []


async def test_at_night_it_is_only_shown(day: Day) -> None:
    now = day.sky.now
    assert now
    day.sky.now = type(now)(now.place, 61, now.temperature, now.today, now.tomorrow)
    day.now = NOW.replace(hour=23)
    assert await day.becomes(binary_sensor__window="on") == []
    assert day.read == ["雨が降っています。寝室の窓が開いています。"]
    assert await day.later(minutes=1) == []
    assert len(day.read) == 1


def plan(at: datetime, title: str = "歯医者") -> Appointment:
    return Appointment(title, at, at + timedelta(hours=1))


async def test_a_plan_begins_soon(day: Day) -> None:
    day.plans.now = (plan(NOW + timedelta(minutes=40)),)
    assert await day.looks() == []
    day.user.on_stage = Stage.GAME
    assert await day.later(minutes=30) == ["10分後の16時から、「歯医者」です。"]
    assert await day.later(minutes=5) == []


# Danger


async def test_danger_is_told_at_any_hour(day: Day) -> None:
    day.now = NOW.replace(hour=3)
    day.user.away, day.user.in_call = 9999, True
    await day.says("もう話しかけないで")
    await day.becomes(binary_sensor__leak="on")
    assert day.core.rang == ["キッチンの水漏れセンサーが、水漏れを知らせています。"]
    assert day.louder == 1
    await day.looks()
    assert len(day.core.rang) == 1
    assert day.core.calls.take("止めて")
    await day.settles()
    # It is still wet an hour later.
    await day.later(minutes=61)
    assert len(day.core.rang) == 2


async def test_danger_can_wait_a_little(day: Day, monkeypatch: pytest.MonkeyPatch) -> None:
    slept: list[float] = []
    goes_on = asyncio.Event()

    async def sleep(seconds: float) -> None:
        slept.append(seconds)
        await goes_on.wait()

    await day.becomes(binary_sensor__leak="on")
    monkeypatch.setattr(speaking, "asyncio", SimpleNamespace(**vars(asyncio) | {"sleep": sleep}))
    reaction = day.core.calls.take("あと5分")
    assert reaction and reaction.later == 300
    await day.settles()
    assert slept == [300]
    goes_on.set()
    await day.settles()
    assert len(day.core.rang) == 2


# In the morning


async def sleeps(day: Day, until: str = "7:40") -> None:
    """The user goes to bed, and comes back in the morning."""
    await day.looks()
    hour, minute = map(int, until.split(":"))
    day.user.away = 9999
    day.now = datetime(2027, 1, 7, hour, minute)
    await day.looks()
    day.user.away = 0


TODAY = "今日は1月7日、木曜日です。今日の渋谷区は弱い雨、最高12度、最低4度です。傘を持って行くとよいです。"


async def test_the_day_begins(day: Day) -> None:
    day.plans.now = (plan(datetime(2027, 1, 7, 10)),)
    await sleeps(day)
    assert await day.looks() == [f"おはようございます、太郎さん。{TODAY}予定は、10時からの「歯医者」です。"]
    assert await day.later(minutes=1) == []
    # After a long breakfast
    day.user.away = 9999
    await day.later(hours=3)
    day.user.away = 0
    assert await day.later(minutes=10) == []


async def test_it_is_too_early_to_speak(day: Day) -> None:
    await sleeps(day, "6:10")
    assert await day.looks() == []
    assert (await day.later(minutes=55))[0].startswith("おはようございます、太郎さん。")


async def test_who_stays_up_late_has_not_slept(day: Day) -> None:
    for _ in range(14):
        assert await day.later(hours=1) == []
    assert day.now.hour == 5


async def test_who_comes_home_in_the_evening_hears_no_good_morning(day: Day) -> None:
    await sleeps(day, "18:00")
    assert await day.looks() == []


async def test_the_weather_has_still_to_come(day: Day, monkeypatch: pytest.MonkeyPatch) -> None:
    forecast = day.sky.now
    assert forecast
    monkeypatch.setattr(day.sky, "_now", None)
    day.knows_the_place = True
    await sleeps(day)
    assert await day.looks() == []
    day.sky.now = forecast
    assert await day.later(seconds=20) == [f"おはようございます、太郎さん。{TODAY}"]


async def test_or_it_does_not_come(day: Day, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(day.sky, "_now", None)
    day.knows_the_place = True
    await sleeps(day)
    assert await day.looks() == []
    assert await day.later(seconds=31) == ["おはようございます、太郎さん。今日は1月7日、木曜日です。"]


async def test_the_user_says_good_morning_first(day: Day) -> None:
    await sleeps(day)
    assert await day.user_says("おはよう、ジャービス") == [TODAY]
    assert day.core.tones == [None]
    assert await day.user_says("おはよう") == []
    assert await day.later(minutes=1) == []


async def test_who_wants_to_be_told_every_morning(day: Day, monkeypatch: pytest.MonkeyPatch) -> None:
    """That is what the greeting is for, if it can tell it."""
    wish = "毎朝起きたら今日の天気と予定を教えて"
    day.plans.now = ()
    said = "はい。朝、「おはよう」と言われたときか、パソコンの前に来られたときに、天気と予定をお伝えします。"
    assert await day.says(wish) == said
    day.plans.now = None
    monkeypatch.setattr(day.sky, "_now", None)
    assert await day.says(wish) == (
        f"{said}天気は、設定の「全般」で「天気の場所」を選ぶと、分かります。"
        "予定は、iPad の JARVIS とつないで、カレンダーの利用を許可すると、分かります。"
    )
    day.another(subjects=("home",))
    no = "設定の「記憶と提案」で「朝と夜のあいさつ」に印を付けると、お伝えできます。"
    assert await day.says(wish) == no == await day.says("寝る前に戸締まりを教えて")


async def test_an_alarm_has_got_the_user_up(day: Day) -> None:
    """That has said good morning already. It is so early that nobody would be spoken to otherwise."""
    await sleeps(day, "5:30")
    day.initiative.woken()
    for _ in range(50):
        await asyncio.sleep(0.001)
    assert day.core.told == [TODAY]


# At night


async def test_good_night(day: Day) -> None:
    day.now = NOW.replace(hour=23)
    assert await day.user_says("おやすみ") == []
    await day.says("明日の朝6時半に起こして")
    day.world.becomes(lock__entrance="unlocked", binary_sensor__window="on")
    day.core.answer = True
    assert await day.user_says("おやすみなさい") == [
        "玄関のスマートロックが開いています。寝室の窓が開いています。明日は、6時30分に起こします。閉めましょうか。",
        "玄関のスマートロックをかけました。",
    ]


async def test_a_nap_is_no_night(day: Day) -> None:
    day.world.becomes(lock__entrance="unlocked")
    assert await day.user_says("おやすみ") == []


# Habits


def has_done(day: Day, what: str, days_ago: int, **so: Any) -> None:
    at = (day.now - timedelta(days=days_ago)).timestamp()
    usual = {"sort": "home", "agreed": 0, "outcome": Outcome.DONE, "late": 0} | so
    with day.store as store:
        store.execute(
            "INSERT INTO deeds (at, what, sort, wish, agreed, outcome, said, late) VALUES (?, ?, ?, '', ?, ?, '', ?)",
            (at, what, usual["sort"], usual["agreed"], usual["outcome"], usual["late"]),
        )


LAMP = "リビングの電気をつける"


async def test_a_habit(day: Day) -> None:
    day.now = NOW.replace(hour=18, minute=32)
    for ago in range(13, -1, -1):
        if (day.now - timedelta(days=ago)).weekday() < 5:
            has_done(day, LAMP, ago)
    day.core.answer = True
    asked, answer = await day.looks()
    assert (
        asked
        == "平日の18時30分ごろに、いつもリビングの電気をつけていますね。これからは、自動でしましょうか。"
    )
    assert answer == "平日の18時30分に、リビングの電気をつけます。"
    assert day.rule.deed == LAMP and day.rule.repeats
    # Now a rule does it.
    assert await day.later(days=1, minutes=1) == []


async def test_a_habit_the_user_wants_to_keep(day: Day) -> None:
    day.now = NOW.replace(hour=18, minute=32)
    for ago in range(13, -1, -1):
        has_done(day, LAMP, ago)
    day.core.answer = False
    assert len(await day.looks()) == 1
    for _ in range(3):
        day.now += timedelta(days=1)
        has_done(day, LAMP, 0)
        assert await day.looks() == []
    assert not day.rules.all


async def test_it_is_spoken_of_when_it_has_just_shown(day: Day) -> None:
    for ago in range(1, 14):
        has_done(day, LAMP, ago)
    assert await day.looks() == []


async def test_what_jarvis_could_not_do_again_is_no_offer(day: Day) -> None:
    for ago in range(13, -1, -1):
        has_done(day, "離れの電気をつける", ago)
    assert await day.looks() == []


# This computer


async def test_this_computer(day: Day) -> None:
    worries = {"disk C:": "C ドライブの空きが少なく、残りは9GBです。"}
    looked: list[Path] = []

    async def sort_them() -> Done:
        return Done("整理しました。")

    def tidy(folder: Path) -> Deed:
        looked.append(folder)
        return Deed("整理する", sort_them, "files")

    day.computer = SimpleNamespace(
        machine=SimpleNamespace(worries=lambda: worries),
        files=SimpleNamespace(clutter=lambda: (Path("Downloads"), 120), tidy=tidy),
    )
    day.allowed["files"] = Leave.GIVEN
    day.core.answer = True
    day.another()
    assert await day.looks() == ["C ドライブの空きが少なく、残りは9GBです。"]
    assert await day.later(minutes=21) == [
        "「ダウンロード」に、ファイルが120個たまっています。種類ごとのフォルダに整理しましょうか。",
        "整理しました。",
    ]
    assert looked


async def test_what_goes_wrong_while_looking_is_no_harm(
    day: Day, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The loop goes on."""
    looks = 0

    async def look() -> None:
        nonlocal looks
        looks += 1
        raise RuntimeError("no idea")

    monkeypatch.setattr(day.initiative, "_look_around", look)
    going_on = asyncio.create_task(day.initiative.run(day.core))
    for _ in range(3):
        day.initiative.stir()
        await asyncio.sleep(0.01)
    assert looks >= 3 and not going_on.done()
    assert "no idea" in caplog.text
    going_on.cancel()


# How everything is


async def test_how_everything_is(day: Day) -> None:
    await day.says("明日の7時に起こして")
    assert await day.says("状況報告") == (
        "特に問題はありません。外はくもり、10度です。次の予約は、明日の7時のアラームです。"
    )
    day.world.becomes(cover__garage="open")
    assert (await day.says("状況は？")).startswith("ガレージが開いています。外は")
