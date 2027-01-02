"""The page 「記憶」 of the window, what was asked on the page 「記録」, and the settings for both."""

import time
from dataclasses import replace
from datetime import datetime

import pytest
from a_window import Open, answer, button, is_ready, seen, write
from conftest import Desk, StubServer
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QPushButton,
    QWidget,
)

from jarvis import config
from jarvis.app import Kept
from jarvis.core.events import Outcome
from jarvis.memory.history import Past
from jarvis.memory.notes import Kind, Note, Source
from jarvis.window.chat import Code
from jarvis.window.main import Window
from jarvis.window.memory import MemoryPage, Writing
from jarvis.window.options import Settings
from jarvis.window.record import RecordPage
from jarvis.window.requests import Request, Requests, pieces
from jarvis.window.views import MEMORY, RECORD

WHEN = datetime(2027, 1, 6, 15, 20).timestamp()


def note(
    number: int, text: str, kind: Kind = Kind.FACT, source: Source = Source.SAID, *, shared: bool = False
) -> Note:
    return Note(number, text, kind, source, shared, WHEN + number)


NOTES = (
    note(1, "妹の誕生日は5月3日"),
    note(2, "「ボス」と呼ぶ", Kind.HOW, shared=True),
    note(3, "コーヒーはブラックで飲む", source=Source.LEARNED),
)


# The page by itself


@pytest.fixture
def page(desk: Desk) -> MemoryPage:
    page = MemoryPage()
    page.resize(700, 600)
    page.show()
    return page


def test_what_is_kept_can_be_read(page: MemoryPage) -> None:
    assert not page._list.isVisible() and not page._add.isEnabled()
    page.show_kept(Kept((), 0, 0))
    assert "まだ何も覚えていません" in seen(page) and not button(page, "全部忘れる…").isVisible()
    page.show_kept(Kept(NOTES, 12, 3))
    shown = seen(page)
    # How to talk comes first, and then the newest.
    places = [
        shown.index(text)
        for text in ("話し方・呼び方", "「ボス」と呼ぶ", "覚えていること", "コーヒー", "妹の誕生日")
    ]
    assert places == sorted(places)
    assert "2027/01/06・言われて覚えた・クラウドの AI にも伝える" in shown
    assert "2027/01/06・会話から覚えた コーヒー" not in shown and "2027/01/06・会話から覚えた" in shown
    assert "12件の書類の中を調べられます。残りの3件を読んでいます。" in shown

    page._search.setText("ｺｰﾋｰ")
    assert "コーヒー" in seen(page) and "妹" not in seen(page)
    page._search.setText("紅茶")
    assert "当てはまるものはありません。" in seen(page)
    page.show_kept(None)
    assert not page._list.isVisible()


def test_nothing_moves_while_nothing_changes(page: MemoryPage) -> None:
    page.show_kept(Kept(NOTES, 0, 0))
    before = page._rows.itemAt(1).widget()  # type: ignore[union-attr]
    page.show_kept(Kept(tuple(replace(note) for note in NOTES), 1, 0))
    assert page._rows.itemAt(1).widget() is before  # type: ignore[union-attr]
    assert "1件の書類の中を調べられます。" in seen(page)


def test_what_the_user_wants_of_it(page: MemoryPage, monkeypatch: pytest.MonkeyPatch) -> None:
    heard: list[object] = []
    page.wants_to_write.connect(heard.append)
    page.dropped.connect(heard.append)
    page.cleared.connect(lambda: heard.append("all"))
    page.wants_settings.connect(lambda: heard.append("settings"))
    page.show_kept(Kept(NOTES, 0, 0))
    button(page, "書き足す…").click()
    button(page, "直す").click()
    button(page, "忘れる").click()
    button(page, "使う書類のフォルダを選ぶ…").click()
    asked = answer(monkeypatch, "やめる")
    button(page, "全部忘れる…").click()
    assert "元には戻せません" in asked[0] and heard == [None, NOTES[1], 2, "settings"]
    answer(monkeypatch, "全部忘れる")
    button(page, "全部忘れる…").click()
    assert heard[-1] == "all"


def test_writing_something_down(desk: Desk) -> None:
    dialog = Writing(None)
    dialog.show()
    heard: list[tuple[object, ...]] = []
    dialog.wanted.connect(lambda *what: heard.append(what))
    button(dialog, "覚える").click()
    assert not heard
    dialog._text.setPlainText("あ" * 201)
    button(dialog, "覚える").click()
    assert "200文字までにしてください（今は201文字）。" in seen(dialog) and not heard
    dialog._text.setPlainText(" 語尾に「にゃ」をつける\n")
    dialog._kind.setCurrentIndex(dialog._kind.findData(Kind.HOW))
    dialog._shared.click()
    button(dialog, "覚える").click()
    assert heard == [("語尾に「にゃ」をつける", Kind.HOW, True)] and isinstance(heard[0][1], Kind)
    # It is being kept. Nobody can click twice.
    assert not button(dialog, "覚える").isEnabled()
    dialog.refuse("覚えられません。")
    assert "覚えられません。" in seen(dialog) and button(dialog, "覚える").isEnabled()

    dialog = Writing(NOTES[1])
    assert dialog._text.toPlainText() == "「ボス」と呼ぶ" and dialog._kind.currentData() == Kind.HOW
    assert dialog._shared.isChecked() and button(dialog, "直す")


# What was asked

ASKED = (
    Past(
        *(4, "PythonでCSVを読み込むコードを書いて", "code", "big", WHEN + 60, WHEN + 91, Outcome.DONE),
        "`csv` を使います。\n```python\nimport csv\n```\n以上です。",
        (),
    ),
    Past(3, "挨拶文を書いて", "write", "big", WHEN, WHEN + 2, Outcome.STOPPED, "", ()),
    Past(2, "明日の天気は？", "search", "Groq", WHEN - 86400, WHEN - 86396, Outcome.FAILED, "", ()),
    Past(
        *(1, "大阪の天気は？", "search", "Groq", WHEN - 86500, WHEN - 86496, Outcome.DONE),
        "**晴れ**です。",
        (("天気の例", "https://example.com/"),),
    ),
)


def lines(requests: Requests) -> list[Request]:
    return [request for request in requests.findChildren(Request) if not request.isHidden()]


def test_what_was_asked_and_what_came_of_it(desk: Desk) -> None:
    requests = Requests()
    requests.resize(700, 600)
    requests.show()
    heard: list[object] = []
    requests.dropped.connect(heard.append)
    requests.followed.connect(heard.append)
    assert "まだ何も頼まれていません" in seen(requests) and not requests._search.isVisible()
    requests.show_requests(ASKED)
    desk.rest()
    program, letter, tomorrow, osaka = lines(requests)
    assert seen(program) == "15:21 ✓ PythonでCSVを読み込むコードを書いて big・31秒"
    assert seen(letter) == "15:20 – 挨拶文を書いて 途中で止めました・big"
    assert seen(tomorrow) == "15:20 ✗ 明日の天気は？ 答えられませんでした・Groq・調べもの"
    assert seen(osaka) == "15:18 ✓ 大阪の天気は？ Groq・調べもの・4秒"
    assert "1月6日（水）" in seen(requests) and "1月5日（火）" in seen(requests)
    # There is nothing to be seen of what came to nothing.
    assert [b.text() for b in letter.findChildren(QPushButton) if b.isVisible()] == ["消す"]

    button(program, "答え").click()
    (code,) = program.findChildren(Code)
    assert "import csv" in code._text.toPlainText() and code.isVisible()
    button(program, "閉じる").click()
    assert not code.isVisible() and button(program, "答え")
    button(osaka, "答え").click()
    button(letter, "消す").click()
    assert heard == [3]

    # What is open stays open when there is something new.
    requests.show_requests(ASKED[1:])
    desk.rest()
    assert button(lines(requests)[-1], "閉じる").isVisible()
    requests._search.setText("晴れ")
    desk.rest()
    assert [request._past.id for request in lines(requests)] == [1]
    requests._search.setText("雪")
    assert "当てはまるものはありません。" in seen(requests)


@pytest.mark.parametrize(
    ("text", "parts"),
    [
        ("こんにちは。", [("こんにちは。", False)]),
        ("こう。\n```python\na = 1\n\nb = 2\n```", [("こう。", False), ("a = 1\n\nb = 2", True)]),
        ("```\nx\n```\nです。", [("x", True), ("です。", False)]),
        # It was cut off in the middle.
        ("```py\nx", [("x", True)]),
        ("", []),
    ],
)
def test_an_answer_in_pieces(text: str, parts: list[tuple[str, bool]]) -> None:
    assert list(pieces(text)) == parts


def test_both_views_can_be_cleared(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    page = RecordPage()
    page.show()
    heard: list[str] = []
    page.cleared.connect(lambda: heard.append("deeds"))
    page.requests_cleared.connect(lambda: heard.append("requests"))
    page.turned.connect(lambda: heard.append("turned"))
    asked = answer(monkeypatch, "消す")
    page.show_requests(ASKED)
    assert not page._clear.isVisible()
    button(page, "頼んだこと").click()
    assert page.looks_at_requests and page._clear.isVisible()
    page._clear.click()
    assert heard == ["turned", "requests"] and "答えも含めて" in asked[0]


# The whole window


@pytest.fixture
def window(desk: Desk, ollama: StubServer, open_window: Open) -> Window:
    window: Window = open_window()
    desk.wait(is_ready(window))
    return window


def writing() -> list[Writing]:
    """The dialog, if there is one."""
    return [w for w in QApplication.topLevelWidgets() if isinstance(w, Writing) and w.isVisible()]


def test_the_memory_is_written_and_read(desk: Desk, window: Window, monkeypatch: pytest.MonkeyPatch) -> None:
    views, app = window._views, window._app
    assert app
    page = views.memory
    write(window, "猫の名前はモモって覚えておいて")
    views.tabs.button(MEMORY).click()
    desk.wait(lambda: "猫の名前はモモ" in seen(page))

    button(page, "直す").click()
    (dialog,) = writing()
    dialog._text.setPlainText("銀行の暗証番号は1234")
    button(dialog, "直す").click()
    desk.wait(lambda: "覚えないことにしています" in seen(dialog))
    dialog._text.setPlainText("猫の名前はミケ")
    button(dialog, "直す").click()
    desk.wait(lambda: not writing())
    desk.wait(lambda: "猫の名前はミケ" in seen(page) and "ここで書いた" in seen(page))

    button(page, "書き足す…").click()
    (dialog,) = writing()
    dialog._text.setPlainText("駐車場は3番")
    button(dialog, "覚える").click()
    desk.wait(lambda: "駐車場は3番" in seen(page))
    button(page, "忘れる").click()
    desk.wait(lambda: "駐車場は3番" not in seen(page))
    assert [note.text for note in app.archive.memory.notes.all] == ["猫の名前はミケ"]
    answer(monkeypatch, "全部忘れる")
    button(page, "全部忘れる…").click()
    desk.wait(lambda: "まだ何も覚えていません" in seen(page))


def test_what_was_asked_is_found_again(desk: Desk, window: Window, monkeypatch: pytest.MonkeyPatch) -> None:
    record = window._views.record
    write(window, "17かける23は？")
    window._views.tabs.button(RECORD).click()
    button(record, "頼んだこと").click()
    desk.wait(lambda: "17かける23は? big・1秒" in seen(record))
    (request,) = lines(record._requests)
    button(request, "答え").click()
    assert request._answer and request._answer.isVisible()
    button(request, "消す").click()
    desk.wait(lambda: "まだ何も頼まれていません" in seen(record))
    assert not record._clear.isVisible()

    write(window, "17かける24は？")
    desk.wait(lambda: "17かける24は?" in seen(record))
    answer(monkeypatch, "消す")
    record._clear.click()
    desk.wait(lambda: "まだ何も頼まれていません" in seen(record))


def settings(window: Window) -> Settings:
    window.open_settings("記憶と提案")
    dialog = window._dialog
    assert isinstance(dialog, Settings)
    return dialog


def boxes(dialog: Settings) -> dict[str, QCheckBox]:
    page = dialog._tabs.currentWidget()
    assert isinstance(page, QWidget)
    return {box.text(): box for box in page.findChildren(QCheckBox)}


def test_the_settings_count_at_once(desk: Desk, window: Window) -> None:
    app = window._app
    assert app
    dialog = settings(window)
    assert dialog.changes() == {}
    box = boxes(dialog)
    for name in ("習慣", "スリープ中でも、起こして鳴らす", "会話の中から、好みや習慣などを自分で覚える"):
        assert box[name].isChecked()
        box[name].click()
    box["ドキュメント"].click()
    for name, value in (("suggest.quiet_from", 23), ("memory.days", 30), ("later.volume", 0)):
        dialog._fields[name][1](value)
    dialog.accept()
    now = config.load()
    assert (
        now.suggest.subjects == ("danger", "greeting", "plans", "home", "pc") and now.suggest.quiet_from == 23
    )
    assert (now.later.wake, now.later.volume) == (False, 0)
    assert (now.memory.learn, now.memory.days, now.memory.folders) == (False, 30, ("documents",))
    # JARVIS goes on, and knows of it.
    desk.wait(lambda: app.initiative.config == now.suggest and app._later == now.later)
    desk.wait(lambda: app.archive._config == now.memory)
    assert window._app is app


def test_the_order_in_the_file_is_no_change(desk: Desk, window: Window) -> None:
    config.change({"suggest.subjects": ("pc", "danger")})
    window._config = config.load()
    dialog = settings(window)
    assert dialog.changes() == {}
    boxes(dialog)["家"].click()
    assert dialog.changes() == {"suggest.subjects": ("danger", "home", "pc")}
    boxes(dialog)["家"].click()
    assert dialog.changes() == {}
    dialog.reject()


def test_the_wheel_moves_the_page_and_changes_nothing(desk: Desk, window: Window) -> None:
    dialog = settings(window)
    desk.rest()
    fields = [*dialog.findChildren(QAbstractSpinBox), *dialog.findChildren(QComboBox)]
    assert len(fields) > 10
    for field in fields:
        turn = QWheelEvent(
            *(QPointF(5, 5), QPointF(field.mapToGlobal(QPoint(5, 5))), QPoint(), QPoint(0, -120)),
            *(Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False),
        )
        QApplication.sendEvent(field, turn)
    assert dialog.changes() == {}
    dialog.reject()


def test_nobody_asks_for_what_nobody_sees(
    desk: Desk, window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = window._app
    assert app
    asked: list[float] = []
    kept = app.kept

    async def counted() -> Kept:
        asked.append(time.monotonic())
        return await kept()

    monkeypatch.setattr(app, "kept", counted)
    write(window, "駐車場は3番って覚えておいて")
    desk.wait(lambda: app.archive.memory.notes.all)
    desk.rest(0.1)
    assert not asked
    window._views.tabs.button(MEMORY).click()
    desk.wait(lambda: asked)
