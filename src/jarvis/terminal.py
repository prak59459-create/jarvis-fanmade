"""The terminal window, in a way that JARVIS never has to wait for it."""

import asyncio
import ctypes
import sys
from typing import Any, cast

from prompt_toolkit.output import Output, create_output

if sys.platform == "win32":
    from ctypes import wintypes

    class _Selection(ctypes.Structure):
        _fields_ = (
            ("flags", wintypes.DWORD),
            ("anchor", wintypes.SHORT * 2),
            ("place", wintypes.SHORT * 4),
        )

    def selecting() -> bool:
        """Whether the user is selecting text in the window."""
        selection = _Selection()
        ctypes.windll.kernel32.GetConsoleSelectionInfo(ctypes.byref(selection))
        return bool(selection.flags)

else:

    def selecting() -> bool:
        """Only Windows stops a program for that."""
        return False


class Terminal:
    """Keeps back what is to be written for as long as the user selects text.

    Windows 10 stops whoever writes into the window then, and a click is
    enough to begin. JARVIS would hear and say nothing until a key is pressed.
    """

    _LOOK_EVERY = 0.2

    def __init__(self, output: Output | None = None) -> None:
        self._screen = output or create_output()
        self._behind = False

    @property
    def output(self) -> Output:
        """What to write to."""
        return cast(Output, self)

    def flush(self) -> None:
        self._behind = selecting()
        if not self._behind:
            self._screen.flush()

    async def keep_up(self) -> None:
        """Writes what was kept back as soon as that is possible."""
        while True:
            await asyncio.sleep(self._LOOK_EVERY)
            if self._behind:
                self.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._screen, name)


Output.register(Terminal)
