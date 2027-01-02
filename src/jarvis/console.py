"""The conversation in a terminal window: what is typed, what is said, and what JARVIS is doing."""

import asyncio
import sys
from collections.abc import AsyncGenerator, Sequence

from prompt_toolkit import PromptSession, print_formatted_text
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.patch_stdout import patch_stdout

from . import commands
from .core.events import (
    Aside,
    Asking,
    Event,
    EventBus,
    JarvisSaid,
    LookedUp,
    MicrophoneTurned,
    Opinion,
    PartLookedUp,
    Problem,
    State,
    StateChanged,
    UserSaid,
)
from .terminal import Terminal

_JARVIS = "ansicyan"
_USER = "ansigreen"
_NOTE = "ansibrightblack"
_PROBLEM = "ansiyellow"

_MOST_PAGES = 3
_MICROPHONE = {
    "off": "マイク: オフ（/mute でオン）",
    "standby": "マイク: 待機中（「ジャービス」と呼ぶか、手を 2 回たたいてください）",
    "open": "マイク: オン",
}

HELP = f"""\
文字を入力して Enter      JARVIS に話しかける
何も入力せずに Enter      話している途中なら黙る。そうでなければ会話を始める・終える
{commands.listed()}（Ctrl+C でも同じ）"""


class Console:
    help = HELP

    def __init__(self, bus: EventBus) -> None:
        self.interactive = sys.stdin.isatty() and sys.stdout.isatty()
        self._terminal = Terminal() if self.interactive else None
        self._state = State.IDLE
        self._session: PromptSession[str] | None = None
        bus.subscribe(self._show)

    def note(self, text: str, *, passing: bool = False) -> None:
        self._print((_NOTE, text))

    async def lines(self) -> AsyncGenerator[str]:
        """Each line the user types, until they want to leave."""
        if not self._terminal:
            while line := await asyncio.to_thread(sys.stdin.readline):
                yield line.strip()
            return
        self._session = PromptSession("> ", bottom_toolbar=self._toolbar, output=self._terminal.output)
        catching_up = asyncio.create_task(self._terminal.keep_up())
        try:
            with patch_stdout():
                while True:
                    try:
                        yield (await self._session.prompt_async()).strip()
                    except (EOFError, KeyboardInterrupt):
                        return
        finally:
            catching_up.cancel()

    def _show(self, event: Event) -> None:
        match event:
            case UserSaid(text=text, by_voice=by_voice):
                # What was typed is on the screen already.
                if by_voice or not self.interactive:
                    self._print((_USER, "あなた  "), ("", text))
            case JarvisSaid(text=text, first=first, by=by):
                name = f"JARVIS（{by}）  " if by else "JARVIS  "
                self._print((_JARVIS, name if first else "        "), ("", text))
            case Asking():
                self._print((_NOTE, f"        {event.shown}"))
            case Opinion(text=text):
                self._print((_NOTE, f"        [{event.title}] {text}"))
            case PartLookedUp(question=question, pages=pages):
                self._print((_NOTE, f"        [{question}]"))
                for line in event.shown.splitlines():
                    self._print((_NOTE, f"        {line}"))
                self._show_pages(pages)
            case LookedUp(pages=pages):
                self._show_pages(pages)
            case Aside(text=text):
                self._print((_NOTE, f"        {text}"))
            case Problem(text=text):
                self._print((_PROBLEM, f"[!] {text}"))
            case MicrophoneTurned(mode=mode):
                if mode:
                    self.note(_MICROPHONE[mode])
            case StateChanged(state=state):
                self._state = state
                if self._session:
                    self._session.app.invalidate()

    def _toolbar(self) -> str:
        return f" {self._state}   Enter: 黙る・会話の開始と終了   /help   /quit"

    def _show_pages(self, pages: Sequence[tuple[str, str]]) -> None:
        for title, url in pages[:_MOST_PAGES]:
            self._print((_NOTE, f"        出典: {title}  {url}"))

    def _print(self, *parts: tuple[str, str]) -> None:
        if self._terminal:
            print_formatted_text(FormattedText(parts), output=self._terminal.output)
        else:
            print("".join(text for _, text in parts), flush=True)
