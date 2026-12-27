"""How work that takes a while, such as the setup, keeps the user informed: in the window, or in a terminal."""

import sys
import time
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

type OnProgress = Callable[[int, int], None]


@dataclass(frozen=True)
class Finding:
    """One of the things that JARVIS needs, and how it is."""

    what: str
    ok: bool
    detail: str
    advice: str = ""
    needed: bool = True


class Teller(Protocol):
    def say(self, text: str) -> None:
        """Something to know."""

    def ask(self, text: str) -> None:
        """Something for the user to do now."""

    def step(self, number: int, of: int, what: str) -> None:
        """The next part of the work begins."""

    def progress(self, what: str, unit: str = "MB") -> AbstractContextManager[OnProgress]:
        """Something that takes a while. It is told how much is done, and how much there is to do."""

    def show(self, findings: Iterable[Finding]) -> None: ...


class OnTerminal:
    def say(self, text: str) -> None:
        print(text, flush=True)

    def ask(self, text: str) -> None:
        print(f"\n{text}…", flush=True)

    def step(self, number: int, of: int, what: str) -> None:
        print(f"\n[{number}/{of}] {what}", flush=True)

    def progress(self, what: str, unit: str = "MB") -> "ProgressLine":
        return ProgressLine(what, unit)

    def show(self, findings: Iterable[Finding]) -> None:
        for f in findings:
            mark = "OK" if f.ok else "NG" if f.needed else "--"
            print(f"[{mark}] {f.what}: {f.detail}", flush=True)
            if f.advice and not f.ok:
                print(f"     → {f.advice}", flush=True)


class ProgressLine:
    """One line on the screen that is written over as the work goes on."""

    def __init__(self, what: str, unit: str = "MB") -> None:
        self._what = what
        self._unit = unit
        self._shown = 0.0
        self._line = ""

    def __enter__(self) -> OnProgress:
        self._write(f"  {self._what} …")
        return self._go_on

    def _go_on(self, done: int, size: int) -> None:
        now = time.monotonic()
        if now - self._shown < 0.5 and done < size:
            return
        self._shown = now
        if self._unit == "MB":
            done, size = round(done / 1e6), round(size / 1e6)
        self._write(f"  {self._what} … {done:,} / {size:,} {self._unit}")

    def __exit__(self, kind: object, error: object, trace: object) -> None:
        self._write(f"  {self._what} … {'失敗' if error else '完了'}")
        print(flush=True)

    def _write(self, line: str) -> None:
        # In a file each state would become a line of its own, so only the last one is written there.
        if sys.stdout.isatty() or line.endswith(("完了", "失敗")):
            print(f"\r{line.ljust(len(self._line))}", end="", flush=True)
        self._line = line
