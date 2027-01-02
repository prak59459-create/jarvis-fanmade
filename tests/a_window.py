"""What a test does with the window, and the AI models behind it: all played by one server."""

from collections.abc import Callable
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextDocument
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QMessageBox, QPushButton, QWidget

from jarvis.window.chat import Words
from jarvis.window.main import Window

END = {"message": {"content": ""}, "done": True}

type Open = Callable[..., Window]


def said(*pieces: str) -> list[dict[str, Any]]:
    return [*({"message": {"content": piece}, "done": False} for piece in pieces), END]


def chat(request: dict[str, Any]) -> Any:
    if not request["messages"]:
        return {"done": True, "done_reason": "load"}
    asked = request["messages"][-1]["content"]
    if request["model"] == "small":
        return said("@")
    if "コード" in asked:
        return said("こう書きます。\n```python\nfor n in range(3):\n", "    print(n)\n```\n**以上**です。")
    return [0.3, *said("391", "です。")]


def bubbles(window: Window) -> list[tuple[str, str]]:
    """Everything in the conversation: what kind it is, and what stands in it."""
    found = []
    for bubble in window._chat._bubbles:
        texts = [
            part.toPlainText() if isinstance(part, Words) else part._text.toPlainText()
            for part in bubble._parts
        ]
        found.append((str(bubble.property("kind")), "\n".join(texts)))
    return found


def last(window: Window) -> tuple[str, str]:
    return (bubbles(window) or [("", "")])[-1]


def report(window: Window) -> str:
    lines = []
    for label in window._page.report.findChildren(QLabel):
        document = QTextDocument()
        document.setHtml(label.text())
        lines.append(document.toPlainText().replace("\\xa0", " "))
    return "\n".join(lines)


def write(window: Window, text: str) -> None:
    entry = window._entry
    entry.setFocus()
    entry.insertPlainText(text)
    QTest.keyClick(entry, Qt.Key.Key_Return)


def is_ready(window: Window) -> Callable[[], bool]:
    return lambda: window._side._ready


def seen(part: QWidget) -> str:
    return " ".join(label.text() for label in part.findChildren(QLabel) if label.isVisibleTo(part))


def button(part: QWidget, text: str) -> QPushButton:
    return next(b for b in part.findChildren(QPushButton) if b.text() == text)


def answer(monkeypatch: pytest.MonkeyPatch, button: str) -> list[str]:
    """What the user will click whenever they are asked. Returns the questions."""
    asked: list[str] = []

    def exec(box: QMessageBox) -> int:
        asked.append(box.text())
        (clicked,) = [b for b in box.buttons() if b.text() == button]
        monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: clicked)
        return 0

    monkeypatch.setattr(QMessageBox, "exec", exec)
    return asked
