"""The home as the screens show it."""

from typing import Any

import pytest
from a_home import home

from jarvis.home import view
from jarvis.home.link import Link, Status


def shown(room: str = "", **states: str) -> dict[str, Any]:
    link = Link("http://ha", "key")
    link.house, link.status, link.name = home(**states), Status.ONLINE, "うち"
    return view.shown(link, room)


def tiles(told: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {thing["id"]: thing for room in told["rooms"] for thing in room["things"]}


def test_the_rooms_in_order() -> None:
    told = shown("寝室")
    assert (told["status"], told["name"], told["room"]) == ("online", "うち", "寝室")
    assert [room["name"] for room in told["rooms"]] == ["リビング", "寝室", "キッチン", "玄関", "そのほか"]
    living = told["rooms"][0]
    # How warm it is belongs to the room, not to a thermometer.
    assert living["about"] == "21.4°  38%"
    assert [thing["name"] for thing in living["things"]] == [
        *("シーリングライト", "スタンドライト", "エアコン", "テレビ", "カーテン", "サーキュレーター"),
        *("ロボット掃除機", "クリスマスツリー"),
    ]
    assert told["scenes"] == [
        {"id": "scene.good_night", "name": "おやすみ", "action": "run_scene"},
        {"id": "script.bed_time", "name": "寝る準備", "action": "run_scene"},
        {"id": "scene.movie", "name": "映画モード", "action": "run_scene"},
    ]


@pytest.mark.parametrize(
    ("id", "state", "seen"),
    [
        ("light.ceiling", "on", ("60%", True, "off", False)),
        ("light.ceiling", "off", ("オフ", False, "on", False)),
        ("light.ceiling", "unavailable", ("応答なし", None, None, False)),
        ("cover.living", "open", ("開", True, "close", False)),
        ("cover.garage", "closed", ("閉", False, "open", True)),
        ("cover.garage", "open", ("開", True, "close", False)),
        ("lock.entrance", "locked", ("施錠", False, "unlock", True)),
        ("lock.entrance", "unlocked", ("解錠", True, "lock", False)),
        ("binary_sensor.window", "on", ("開", True, None, False)),
        ("vacuum.cleaner", "cleaning", ("掃除中", True, "return_to_base", False)),
        ("switch.vent", "off", ("オフ", False, "on", False)),
        ("sensor.power", "412", ("412 W", None, None, False)),
    ],
)
def test_one_thing(id: str, state: str, seen: tuple[Any, ...]) -> None:
    thing = tiles(shown(**{id.replace(".", "__"): state}))[id]
    assert (thing["text"], thing["on"], thing["tap"], thing["asks"]) == seen


def test_what_can_be_set() -> None:
    things = tiles(shown())
    assert things["light.ceiling"]["level"] == {
        "name": "明るさ",
        "action": "set_brightness",
        "value": 60.0,
        "low": 1,
        "high": 100,
        "step": 1,
        "unit": "%",
    }
    # A lamp that is off stands at nothing, whatever it remembers.
    assert tiles(shown(light__ceiling="off"))["light.ceiling"]["level"]["value"] == 0
    assert "level" not in things["light.kitchen"]
    air = things["climate.living"]
    assert (air["level"]["value"], air["level"]["step"], air["level"]["unit"]) == (22.0, 0.5, "°")
    assert air["modes"] == {
        "action": "set_mode",
        "value": "暖房",
        "choices": ["冷房", "暖房", "除湿", "送風", "自動"],
    }
