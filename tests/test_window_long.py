"""The window is open for weeks: thousands of sentences, and a home in which something changes all the time."""

import gc
from typing import Any

import psutil
from a_window import Open, bubbles, is_ready
from conftest import Desk, StubServer
from PySide6.QtWidgets import QApplication

from jarvis import health
from jarvis.core.events import (
    Aside,
    Errand,
    Errands,
    JarvisSaid,
    LookedUp,
    Opinion,
    Panel,
    Problem,
    Recorded,
    Remembered,
    Rings,
    Source,
    State,
    StateChanged,
    Talking,
    UserSaid,
)
from jarvis.window.main import Window

_TEXT = "それは **次のとおり** です。詳しくは https://example.com/page を見てください。"


def home(number: int) -> Panel:
    """Something is different each time, and now and then another thing is there."""
    level = {
        **{"name": "明るさ", "action": "set_brightness", "value": number % 100},
        **{"low": 0, "high": 100, "step": 1, "unit": "%"},
    }
    things: list[dict[str, Any]] = [
        {
            **{"id": f"light.{n}", "name": f"照明{n}", "kind": "light", "on": bool((number + n) % 2)},
            **{"text": f"{number % 100}%", "tap": "turn_on", "asks": False, "level": level},
        }
        for n in range(6 + number // 40 % 2)
    ]
    rooms = [{"name": name, "about": f"{number % 30}.5°", "things": things} for name in ("リビング", "寝室")]
    scenes = [{"id": "scene.film", "name": "映画モード", "action": "run_scene"}]
    return Panel("home", {"status": "online", "name": "家", "room": "", "rooms": rooms, "scenes": scenes})


def later(number: int) -> Panel:
    rule = {"id": number, "kind": "alarm", "what": f"{number}番目の用事", "when": "毎朝7時"}
    times = {"due": 2e9 + number, "length": 0.0, "active": True, "pauses": True}
    return Panel("later", {"rules": [{**rule, **times}] * (number % 3)})


def live(desk: Desk, window: Window, begin: int, end: int) -> None:
    for turn in range(begin, end):
        working = Errand(turn, f"{turn}回目の調べもの", State.SEARCHING, "JARVIS", 0.0)
        for event in (
            StateChanged(State.LISTENING),
            UserSaid(turn, f"{turn}回目の質問です。", True),
            Errands((working,)),
            JarvisSaid(turn, _TEXT, Source.QUICK),
            Talking(True),
            JarvisSaid(turn, "print('hello')", Source.EXPERT, code=True),
            JarvisSaid(turn, "以上です。", Source.EXPERT, first=False),
            Opinion(turn, "Groq", "そのとおりです。"),
            LookedUp(turn, (("例のページ", "https://example.com/page"),)),
            Aside("Web で調べました。"),
            Problem("うまくいきませんでした。「準備と点検」を見てください。"),
            Rings("timer", "パスタ"),
            Rings(),
            home(turn),
            later(turn),
            Recorded(),
            Remembered(),
            Errands(()),
            Talking(False),
            StateChanged(State.IDLE),
        ):
            window._show(event)
        if turn % 5 == 0:
            desk.rest(0.001)


def takes(desk: Desk) -> tuple[int, int, int]:
    """How many parts the windows have, how many things Python keeps, and the memory in MiB."""
    desk.rest(0.2)
    gc.collect()
    return len(QApplication.allWidgets()), len(gc.get_objects()), health.own_memory(psutil.Process())


def test_it_takes_up_no_more_than_after_the_first_hours(
    desk: Desk, ollama: StubServer, open_window: Open
) -> None:
    window = open_window()
    desk.wait(is_ready(window))
    live(desk, window, 0, 60)
    parts, things, memory = takes(desk)
    live(desk, window, 60, 240)
    parts_now, things_now, memory_now = takes(desk)
    assert len(bubbles(window)) == 200
    assert abs(parts_now - parts) <= 20
    assert things_now - things < 2000
    assert memory_now - memory < 40
