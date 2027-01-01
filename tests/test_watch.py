"""When something counts as having happened."""

from datetime import datetime, timedelta

from a_world import World

from jarvis.routines.conditions import Becomes, Begins, Comes, Crosses, Opens, Rains, Rests, Those, read
from jarvis.routines.watch import Watch

NOW = datetime(2027, 1, 6, 15, 20)
DOOR, WINDOW = frozenset({"binary_sensor.door"}), frozenset({"binary_sensor.window"})


class Looking:
    """Looks again and again at something that is waited for."""

    def __init__(self, text: str) -> None:
        self.world = World()
        found = read(f"{text}教えて", self.world)
        assert found
        self.watch = Watch(found.condition)
        self.now = NOW

    def sees(self, seconds: float = 0, *, matters: bool = True, **states: str) -> Those:
        self.now += timedelta(seconds=seconds)
        self.world.becomes(**states)
        return self.watch.look(self.world, self.now, matters=matters)


def test_what_was_so_at_the_first_look_is_nothing_new() -> None:
    door = Looking("玄関のドアが開いたら")
    assert isinstance(door.watch.condition, Becomes)
    assert not door.sees(binary_sensor__door="on")
    assert not door.sees(binary_sensor__door="off")
    assert door.sees(binary_sensor__door="on") == DOOR
    assert not door.sees(60)


def test_each_of_several_counts_alone() -> None:
    windows = Looking("窓が開いたら")
    windows.sees(binary_sensor__window="off", binary_sensor__kitchen_window="off")
    assert windows.sees(binary_sensor__window="on") == WINDOW
    assert windows.sees(5, binary_sensor__kitchen_window="on") == {"binary_sensor.kitchen_window"}


def test_over_the_line_counts_from_the_first_look() -> None:
    warm = Looking("リビングの温度が25度を超えたら")
    assert isinstance(warm.watch.condition, Crosses)
    assert warm.sees(sensor__living_temperature="26")
    assert warm.watch.told == {"sensor.living_temperature"}
    # Whoever knows that it was told already does not tell it again.
    again = Watch(warm.watch.condition, warm.watch.told)
    assert not again.look(warm.world, warm.now)


def test_something_has_to_last() -> None:
    window = Looking("寝室の窓が10分開けっぱなしなら")
    assert not window.sees(binary_sensor__window="on")
    assert window.watch.soon(window.now) == 600
    assert not window.sees(599)
    assert window.watch.soon(window.now) == 1
    assert window.sees(1) == WINDOW
    assert window.watch.soon(window.now) is None
    assert not window.sees(6000)


def test_a_machine_comes_to_rest() -> None:
    washer = Looking("洗濯機が終わったら")
    assert isinstance(washer.watch.condition, Rests)
    assert not washer.sees(sensor__washer="0.4") and not washer.sees(600)
    assert not washer.sees(sensor__washer="410")
    # Between two rounds it stands still for a moment.
    assert not washer.sees(600, sensor__washer="0.4")
    assert not washer.sees(60, sensor__washer="300")
    assert not washer.sees(600, sensor__washer="0.4")
    assert washer.watch.soon(washer.now) == 120
    assert washer.sees(120) == {"sensor.washer"}


def test_outside_the_hours_nothing_counts() -> None:
    door = Looking("玄関のドアが開いたら")
    door.sees(binary_sensor__door="off")
    assert not door.sees(binary_sensor__door="on", matters=False)
    assert not door.sees(60)
    door.sees(binary_sensor__door="off")
    assert door.sees(binary_sensor__door="on")


def test_what_is_still_so_when_the_hours_begin() -> None:
    warm = Looking("リビングの温度が25度を超えたら")
    assert not warm.sees(sensor__living_temperature="26", matters=False)
    assert warm.sees(60)


def test_what_else_there_is() -> None:
    assert isinstance(Looking("Steamを開いたら").watch.condition, Opens)
    assert isinstance(Looking("雨が降ってきたら").watch.condition, Rains)
    assert isinstance(Looking("パソコンがついたら").watch.condition, Begins)
    assert isinstance(Looking("太郎が帰ってきたら").watch.condition, Comes)
