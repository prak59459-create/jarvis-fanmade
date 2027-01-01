"""All that rules can wait for, as it really is, and what the computer does for an alarm."""

import asyncio
import sys
from datetime import datetime, timedelta
from typing import Any

import pytest
from a_computer import apps
from a_world import World

from jarvis import weather
from jarvis.core.hands import CannotDo
from jarvis.home.home import Home
from jarvis.home.link import Status
from jarvis.pc import presence, sound, windows
from jarvis.pc.presence import Stage
from jarvis.pc.sound import Level
from jarvis.pc.wake import Waker
from jarvis.pc.windows import Window
from jarvis.routines import loud
from jarvis.routines.world import Around


class Link:
    status = Status.ONLINE

    def __init__(self) -> None:
        self.house = World().house

    def changed_by(self, mark: str) -> set[str]:
        return set()


def weather_now(code: int) -> weather.Weather:
    day = weather.Day(0, 12, 4, 0)
    return weather.Weather("東京都 渋谷区", code, 9.5, day, day)


def test_the_home_counts_only_while_it_can_be_seen() -> None:
    link, home = Link(), None
    world = Around(lambda: home, None, weather.Sky())
    assert world.house is None and world.meant("玄関のドアが開いている？") is None
    home = Home(link, "")  # type: ignore[arg-type]
    assert world.house is link.house and world.meant("玄関のドアが開いている？")
    link.status = Status.UNREACHABLE
    assert world.house is None


@pytest.mark.parametrize(
    ("code", "falls"), [(0, False), (3, False), (45, False), (51, True), (61, True), (75, True), (95, True)]
)
def test_rain(code: int, falls: bool) -> None:
    sky = weather.Sky()
    world = Around(lambda: None, None, sky)
    assert world.rains is None
    sky.now = weather_now(code)
    assert world.rains is falls


async def test_apps_that_are_open(monkeypatch: pytest.MonkeyPatch) -> None:
    there: list[Window] = []
    alive = {7}
    on_stage = (Stage.FREE, 0)
    monkeypatch.setattr(windows, "windows", lambda: list(there))
    monkeypatch.setattr(presence, "stage", lambda: on_stage)
    monkeypatch.setattr("psutil.pid_exists", lambda pid: pid in alive)
    world = Around(lambda: None, apps(), weather.Sky())
    assert world.app("ディスコード") == "Discord" and world.app("花子") == ""
    assert world.is_open("Discord") is None, "nobody has looked yet"
    await world.look()
    assert world.is_open("Discord") is False and world.is_open("") is False
    there.append(Window(1, "友達 - Discord", 5, "Discord", "Discord"))
    await world.look()
    assert world.is_open("Discord") and not world.is_open("メモ帳")

    # A game has the whole screen, and goes on while the user looks at something else.
    on_stage = (Stage.GAME, 7)
    await world.look()
    assert world.is_open("")
    on_stage = (Stage.FREE, 0)
    await world.look()
    assert world.is_open("")
    alive.clear()
    await world.look()
    assert not world.is_open("")


class Loudspeaker:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, level: Level | None) -> None:
        self.level = level
        monkeypatch.setattr(sound, "level", self._level)
        monkeypatch.setattr(sound, "set_level", self._set)

    def _level(self) -> Level:
        if self.level is None:
            raise CannotDo(sound.NO_SPEAKER)
        return self.level

    def _set(self, to: Level) -> None:
        self._level()
        self.level = to


@pytest.mark.parametrize(
    ("before", "meanwhile"),
    [
        (Level(10), Level(40)),
        (Level(0, muted=True), Level(40)),
        (Level(70, muted=True), Level(70)),
        (Level(70), Level(70)),
        (None, None),
    ],
)
async def test_an_alarm_can_be_heard(
    before: Level | None, meanwhile: Level | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    speaker = Loudspeaker(monkeypatch, before)
    async with loud.at_least(40):
        assert speaker.level == meanwhile
    assert speaker.level == before


async def test_who_turns_it_down_meanwhile_is_right(monkeypatch: pytest.MonkeyPatch) -> None:
    speaker = Loudspeaker(monkeypatch, Level(10))
    async with loud.at_least(40):
        speaker.level = Level(20)
    assert speaker.level == Level(20)
    async with loud.at_least(0):
        assert speaker.level == Level(20)


async def test_it_is_turned_down_again_even_if_jarvis_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    speaker = Loudspeaker(monkeypatch, Level(10))
    rings = asyncio.Event()

    async def ring() -> None:
        async with loud.at_least(40):
            rings.set()
            await asyncio.Event().wait()

    ringing = asyncio.create_task(ring())
    await rings.wait()
    assert speaker.level == Level(40)
    ringing.cancel()
    await asyncio.gather(ringing, return_exceptions=True)
    assert speaker.level == Level(10)


def test_the_computer_takes_orders_about_its_sleep() -> None:
    """Whether it really wakes up can't be tried here, but Windows has to accept what it is told."""
    waker = Waker()
    waker.stay_awake(True)
    at: Any = datetime.now() + timedelta(hours=1)
    waker.wake_at(at)
    waker.wake_at(None)
    waker.stay_awake(False)
    waker.close()


def test_who_is_at_the_computer() -> None:
    assert presence.idle() >= 0
    stage, pid = presence.stage()
    assert stage in Stage and pid >= 0
    if sys.platform != "win32":
        assert (stage, pid) == (Stage.FREE, 0)
