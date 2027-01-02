"""The page 「予約」 of the window, and what rings above all the pages."""

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import pytest
from a_window import Open, button, is_ready, seen
from conftest import Desk, StubServer
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QProgressBar

from jarvis.core.events import Errand, Errands, JarvisSaid, Rings, Source, State, StateChanged
from jarvis.window.later import LaterPage, Tile, countdown
from jarvis.window.main import Window
from jarvis.window.options import Settings
from jarvis.window.ringing import Ringing
from jarvis.window.views import CHAT, LATER

NOW = datetime(2027, 1, 6, 15, 20)
CALM: dict[str, Any] = {"quiet": False, "until": None, "refused": []}


def rule(number: int, **so: Any) -> dict[str, Any]:
    usual = {"id": number, "kind": "reminder", "what": "薬を飲む", "when": "", "due": None}
    return usual | {"length": 0.0, "active": True, "pauses": False} | so


def at(**later: float) -> float:
    return (NOW + timedelta(**later)).timestamp()


RULES = [
    rule(1, kind="timer", what="パスタ", due=at(seconds=90), length=480.0),
    rule(2, what="洗濯物を取り込む", due=at(hours=1, minutes=30)),
    rule(3, kind="alarm", what="アラーム", when="平日の7時", due=at(hours=15, minutes=40), pauses=True),
    rule(4, what="家賃を振り込む", when="毎月25日の9時", due=at(days=18, hours=17, minutes=40), pauses=True),
    rule(5, kind="task", what="寝室の電気をつける", when="玄関のドアが開いたら", pauses=True),
    rule(6, kind="alarm", what="アラーム", when="土日の9時", active=False, pauses=True),
]


@pytest.fixture
def page(desk: Desk) -> LaterPage:
    page = LaterPage(now=NOW.timestamp)
    page.resize(700, 600)
    page.wake(True)
    page.show()
    return page


def listens(page: LaterPage) -> list[tuple[object, ...]]:
    """All that the user wants, as it comes."""
    heard: list[tuple[object, ...]] = []
    for signal in (page.wanted, page.dropped, page.paused, page.hushed, page.allowed_again):
        signal.connect(lambda *what: heard.append(what))
    return heard


def test_what_comes_and_when(page: LaterPage) -> None:
    assert "予約はありません" in seen(page)
    page.show_rules({"rules": RULES})
    timer, soon, tomorrow, month, if_so, at_rest = page._tiles
    assert seen(timer) == "1:30 タイマー パスタ"
    (bar,) = timer.findChildren(QProgressBar)
    assert bar.isVisible() and bar.value() == round(1000 * 90 / 480)
    assert seen(soon) == "16:50 あと1時間30分 お知らせ 洗濯物を取り込む"
    # What it is called says nothing that is not known from its kind.
    assert seen(tomorrow) == "7:00 明日（木） アラーム 平日の7時"
    assert seen(month) == "9:00 1月25日（月） お知らせ 家賃を振り込む 毎月25日の9時"
    assert seen(if_so) == "もし 予約 寝室の電気をつける 玄関のドアが開いたら"
    assert seen(at_rest) == "– アラーム 土日の9時"
    assert not any(tile.findChildren(QProgressBar)[0].isVisible() for tile in page._tiles[1:])
    shown = seen(page)
    assert shown.index("これから") < shown.index("そうなったら") < shown.index("止めているもの")
    # What comes once cannot be put to rest: it is either wanted or not.
    assert [bool(tile.findChildren(QCheckBox)) for tile in page._tiles] == [
        False,
        False,
        True,
        True,
        True,
        True,
    ]


def test_the_time_goes_by_while_somebody_looks(desk: Desk) -> None:
    now = [NOW.timestamp()]
    page = LaterPage(now=lambda: now[0])
    page.wake(True)
    page.show()
    page.show_rules({"rules": RULES})
    now[0] += 61
    desk.wait(lambda: seen(page._tiles[0]).startswith("0:29"))
    page.hide()
    now[0] += 20
    desk.rest(0.3)
    assert page._tiles[0]._at.text() == "0:29"
    page.show()
    assert page._tiles[0]._at.text() == "0:09"
    now[0] += 60
    desk.wait(lambda: page._tiles[0]._at.text() == "0:00")


@pytest.mark.parametrize(
    ("seconds", "shown"),
    [(0, "0:00"), (0.2, "0:01"), (59.4, "1:00"), (61, "1:01"), (3600, "1:00:00"), (3847, "1:04:07")],
)
def test_the_countdown(seconds: float, shown: str) -> None:
    assert countdown(seconds) == shown


def test_what_can_be_done_about_it(page: LaterPage) -> None:
    heard = listens(page)
    page.show_rules({"rules": RULES})
    button(page._tiles[1], "消す").click()
    assert page._tiles[2].active.isChecked() and not page._tiles[5].active.isChecked()
    page._tiles[2].active.click()
    page._tiles[5].active.click()
    assert heard == [(2,), (3, True), (6, False)]


def test_the_same_again_changes_nothing(page: LaterPage) -> None:
    page.show_rules({"rules": RULES})
    before = page._tiles[0]
    page.show_rules({"rules": [dict(rule) for rule in RULES]})
    assert page._tiles[0] is before
    page.show_rules({"rules": RULES[1:]})
    assert len(page._tiles) == 5
    page.wake(False)
    assert not page._tiles and not page._speaks.isVisible() and not page._entry.isEnabled()


def test_when_jarvis_speaks_by_itself(desk: Desk, page: LaterPage) -> None:
    heard = listens(page)
    page.show_suggest(CALM)
    speaks = page._speaks
    assert "自分から話しかけます。" in seen(speaks) and "もう知らせないこと" not in seen(speaks)
    button(speaks, "今日は話しかけない").click()
    refused = [{"about": "downloads", "text": "ダウンロードに、30GBたまっています。"}]
    page.show_suggest({"quiet": True, "until": at(hours=15, minutes=40), "refused": refused})
    desk.rest()
    assert "明日の7時まで、自分からは話しかけません。" in seen(speaks)
    assert "もう知らせないこと ダウンロードに、30GBたまっています。" in seen(speaks)
    button(speaks, "また知らせる").click()
    page.show_suggest({"quiet": True, "until": None, "refused": []})
    assert "自分からは話しかけません。" in seen(speaks) and "まで" not in seen(speaks)
    button(speaks, "話しかけてよい").click()
    assert heard == [(True,), ("downloads",), (False,)]


# The whole window


@pytest.fixture
def window(desk: Desk, ollama: StubServer, open_window: Open) -> Window:
    window: Window = open_window()
    desk.wait(is_ready(window))
    window._views.tabs.button(LATER).click()
    return window


def put_in(desk: Desk, window: Window, text: str) -> str:
    """Writes it on the page. Returns what the page says to it."""
    page = window._views.later
    page._entry.setText(text)
    QTest.keyClick(page._entry, Qt.Key.Key_Return)
    # Nothing is sent twice.
    assert not page._add.isEnabled()
    QTest.keyClick(page._entry, Qt.Key.Key_Return)
    desk.wait(page._add.isEnabled)
    return page._said.text()


def tiles(window: Window) -> Callable[[], list[Tile]]:
    return lambda: window._views.later._tiles


def test_something_is_put_in_and_taken_out_again(desk: Desk, window: Window) -> None:
    page = window._views.later
    app = window._app
    assert app
    assert put_in(desk, window, "平日の7時に起こして") == "平日の7時に、アラームを鳴らします。"
    desk.wait(lambda: len(page._tiles) == 1)
    assert page._entry.text() == "" and "アラーム" in seen(page._tiles[0])
    page._tiles[0].active.click()
    desk.wait(lambda: "止めているもの" in seen(page))
    assert not page._tiles[0].active.isChecked() and not app.rules[0].active
    page._tiles[0].active.click()
    desk.wait(lambda: app.rules[0].active)
    desk.wait(lambda: "これから" in seen(page))

    # What is not understood stays there to be corrected.
    assert "分かりませんでした" in put_in(desk, window, "なんとなくいい感じにして")
    assert page._entry.text() == "なんとなくいい感じにして"
    button(page._tiles[0], "消す").click()
    desk.wait(lambda: not page._tiles)
    assert not app.rules


def test_to_be_left_in_peace(desk: Desk, window: Window) -> None:
    speaks = window._views.later._speaks
    app = window._app
    assert app
    button(speaks, "今日は話しかけない").click()
    desk.wait(lambda: "まで、自分からは話しかけません。" in seen(speaks))
    assert app.initiative.hushed_until == app.initiative.next_morning
    button(speaks, "話しかけてよい").click()
    desk.wait(lambda: "自分から話しかけます。" in seen(speaks))
    button(speaks, "話題と時間を選ぶ…").click()
    dialog = window._dialog
    assert isinstance(dialog, Settings)
    assert dialog._tabs.tabText(dialog._tabs.currentIndex()) == "記憶と提案"
    dialog.reject()


def test_it_rings_above_everything(desk: Desk, window: Window) -> None:
    put_in(desk, window, "1秒タイマー")
    ringing = window._ringing
    desk.wait(ringing.isVisible)
    assert seen(ringing) == "1秒経ちました。" and window._views.later.isVisible()
    button(ringing, "あと1分").click()
    desk.wait(lambda: not ringing.isVisible())
    desk.wait(lambda: len(tiles(window)()) == 1)
    assert tiles(window)()[0]._rule["length"] == 60

    put_in(desk, window, "1秒後に教えて")
    desk.wait(ringing.isVisible)
    button(ringing, "止める").click()
    desk.wait(lambda: not ringing.isVisible())
    assert len(tiles(window)()) == 1


def test_a_note_only_wants_to_be_seen(desk: Desk) -> None:
    ringing = Ringing()
    assert not ringing.isVisible()
    heard: list[object] = []
    ringing.stopped.connect(lambda: heard.append("stop"))
    ringing.put_off.connect(heard.append)
    ringing.show_call(Rings("note", "薬を飲む時間です。", 600.0))
    assert ringing.isVisible()
    button(ringing, "わかった").click()
    button(ringing, "あと10分").click()
    assert heard == ["stop", 600.0]
    ringing.show_call(Rings())
    assert not ringing.isVisible()


def test_what_goes_on_is_told_at_the_side(
    desk: Desk, window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [1000.0]
    monkeypatch.setattr("jarvis.window.side.time.perf_counter", lambda: now[0])
    side = window._side
    title = "家庭用の蓄電池の値段と、国や自治体からもらえる補助金を、詳しく調べて"
    work = [Errand(1, title, State.SEARCHING, "", 990.0), Errand(2, "挨拶文を書いて", State.IDLE, "", 995.0)]
    window._show(StateChanged(State.SEARCHING))
    window._show(Errands(tuple(work)))
    first, second = side._hint.text().split("\n")
    assert (
        first.startswith("家庭用の蓄電池")
        and first.endswith("…  10秒")
        and second == "挨拶文を書いて  順番待ち"
    )
    # What is over in a moment is not worth a line.
    window._show(Errands((Errand(3, "天気は？", State.SEARCHING, "", 999.5),)))
    assert side._hint.text() == ""
    now[0] += 3
    desk.wait(lambda: side._hint.text() == "天気は？  4秒", 3)
    window._show(Errands(tuple(Errand(n, f"{n}番", State.THINKING, "", 900.0) for n in range(4))))
    assert side._hint.text() == "0番  103秒\n1番  103秒\nほか2件"
    window._show(Errands(()))
    assert side._hint.text() == ""


def test_what_jarvis_says_is_seen_on_every_page(desk: Desk, window: Window) -> None:
    views = window._views
    window._show(JarvisSaid(1, "391です。", Source.EXPERT))
    assert views._latest.isVisible() and views._latest.text() == "391です。"
    window._show(JarvisSaid(2, "あ" * 200, Source.EXPERT))
    assert views._latest.text().endswith("…（続きは「会話」に）") and len(views._latest.text()) < 180
    views.tabs.button(CHAT).click()
    window._show(JarvisSaid(3, "以上です。", Source.QUICK))
    assert not views._latest.isVisible()
