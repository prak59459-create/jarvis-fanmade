"""What comes in at the bottom, as it gets painted."""

from conftest import Desk
from PySide6.QtCore import QEvent, QObject, QUrl
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from jarvis.core.events import Asking, JarvisSaid, Opinion, PartLookedUp, Source, UserSaid
from jarvis.tell import Finding
from jarvis.window.chat import Bubble, Conversation, Words
from jarvis.window.column import Column
from jarvis.window.report import Report


class Eye(QObject):
    """Looks at everything that is painted, and writes down what is cut off or lies on something else."""

    def __init__(self, column: Column) -> None:
        super().__init__()
        self._column = column
        self.painted = 0
        self.wrong: list[str] = []

    def eventFilter(self, seen: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Paint and isinstance(seen, QWidget):
            inner = self._column.widget()
            if inner and seen.parentWidget() is inner:
                self.painted += 1
                self._look(seen, [w for w in inner.children() if isinstance(w, QWidget) and w is not seen])
        return False

    def _look(self, seen: QWidget, others: list[QWidget]) -> None:
        if any(other.isVisible() and other.geometry().intersects(seen.geometry()) for other in others):
            self.wrong.append(f"{seen.geometry()} lies on another one")
        if isinstance(seen, QLabel) and seen.height() < seen.heightForWidth(seen.width()):
            self.wrong.append(f"{seen.text()} is cut off")
        if isinstance(seen, Bubble) and any(p.geometry().bottom() > seen.height() for p in seen._parts):
            self.wrong.append("a bubble is smaller than its text")


def show(screen: QApplication, column: Column) -> Eye:
    column.resize(600, 300)
    column.show()
    for _ in range(5):
        screen.processEvents()
    eye = Eye(column)
    screen.installEventFilter(eye)
    return eye


def at_the_end(column: Column) -> bool:
    bar = column.verticalScrollBar()
    return bar.maximum() > 0 and bar.value() == bar.maximum()


def test_the_lines_of_a_report_are_never_cut_off(desk: Desk, screen: QApplication) -> None:
    report = Report()
    eye = show(screen, report)
    for number in range(12):
        report.show_findings([Finding(f"{number}", False, "ありません", "使うなら、登録してください。")])
        screen.processEvents()
        report.say("長い文は、幅に合わせて折り返します。" * 5)
        screen.processEvents()
    screen.removeEventFilter(eye)
    assert eye.painted > 24
    assert not eye.wrong
    assert at_the_end(report)
    report.clear()
    assert not (inner := report.widget()) or not inner.findChildren(QLabel)
    report.close()


def test_what_several_have_found_is_shown_by_itself(screen: QApplication) -> None:
    talk = Conversation()
    followed: list[str] = []
    talk.followed.connect(followed.append)
    talk.show_event(Asking(1, "Groq", True, "値段の動き"))
    found = "- 春に下がった（店の例 2026年4月）\n- 秋に上がった"
    talk.show_event(PartLookedUp(1, "値段の動き", "Groq", found, (("店の例", "https://example.com/"),)))
    talk.show_event(PartLookedUp(1, "色の種類"))
    talk.show_event(Opinion(1, "Groq", "青です。", reconsidered=True))
    asking, prices, colours, opinion = (
        [label.text() for label in bubble.findChildren(QLabel)]
        + [part.toPlainText() for part in bubble._parts if isinstance(part, Words)]
        for bubble in talk._bubbles
    )
    assert asking == ["「値段の動き」を Groq で調べています…"]
    assert prices == ["値段の動き", "•  春に下がった（店の例 2026年4月）\n•  秋に上がった", "出典: 店の例"]
    assert colours == ["色の種類", "（調べられませんでした）"]
    assert opinion == ["Groq の見直した答え", "青です。"]
    sources = talk._bubbles[1]._parts[-1]
    assert isinstance(sources, Words)
    sources.anchorClicked.emit(QUrl("https://example.com/"))
    assert followed == ["https://example.com/"]
    talk.close()


def test_the_bubbles_never_lie_on_top_of_each_other(desk: Desk, screen: QApplication) -> None:
    talk = Conversation()
    eye = show(screen, talk)
    for turn in range(6):
        talk.show_event(UserSaid(turn, "富士山の高さを教えて", True))
        screen.processEvents()
        for number in range(4):
            code = number == 2
            text = (
                "print('富士山')"
                if code
                else "日本でいちばん高い山で、静岡県と山梨県にまたがっています。" * 2
            )
            talk.show_event(JarvisSaid(turn, text, Source.EXPERT, first=not number, code=code))
            screen.processEvents()
    for width in (500, 340, 700):
        talk.resize(width, 300)
        screen.processEvents()
    screen.removeEventFilter(eye)
    assert eye.painted > 30
    assert not eye.wrong
    assert at_the_end(talk)
    talk.close()
