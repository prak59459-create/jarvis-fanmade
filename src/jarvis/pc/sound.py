"""How loud the computer is: all of it, or one app alone.

Windows keeps that behind objects of COM. Each has a table of functions, and
only a handful of them are called here, so no library is needed for it.
"""

import ctypes
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from ..core.hands import CannotDo


@dataclass(frozen=True)
class Level:
    percent: int
    muted: bool = False


NO_SPEAKER = "スピーカーが見つかりません。"


if sys.platform == "win32":
    from ctypes import wintypes

    import psutil

    _ole = ctypes.WinDLL("ole32")
    _WINDOWS = 0x17
    _OTHER_KIND_OF_THREAD = -2147417850
    _OUT, _FOR_ALL = 0, 1

    class _Guid(ctypes.Structure):
        _fields_ = (("data", ctypes.c_ubyte * 16),)

    def _id(text: str) -> _Guid:
        made = _Guid()
        _ole.CLSIDFromString(f"{{{text}}}", ctypes.byref(made))
        return made

    _ole.CLSIDFromString.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(_Guid))
    _ole.CoInitializeEx.argtypes = (ctypes.c_void_p, wintypes.DWORD)
    _ole.CoInitializeEx.restype = ctypes.c_long
    _ole.CoCreateInstance.argtypes = (
        ctypes.POINTER(_Guid),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_Guid),
        ctypes.POINTER(ctypes.c_void_p),
    )
    _ole.CoCreateInstance.restype = ctypes.HRESULT

    _DEVICES = _id("BCDE0395-E52F-467C-8E3D-C4579291692E")
    _I_DEVICES = _id("A95664D2-9614-4F35-A746-DE8DB63617E6")
    _I_LEVEL = _id("5CDF2C82-841E-4546-9722-0CF74078229A")
    _I_SESSIONS = _id("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")
    _I_SESSION = _id("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D")
    _I_OWN_LEVEL = _id("87CE5498-68D6-44E5-9215-6DA47EF883D8")

    class _Object:
        """An object of COM. Its functions are known by their places in the table."""

        def __init__(self, held: list["_Object"]) -> None:
            self.at = ctypes.c_void_p()
            held.append(self)

        def call(self, place: int, *given: Any) -> None:
            table = ctypes.cast(self.at, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
            # Numbers are given as ctypes, so their types say what the function takes.
            kinds = [type(one) if isinstance(one, ctypes._SimpleCData) else ctypes.c_void_p for one in given]
            ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *kinds)(table[place])(self.at, *given)

        def let_go(self) -> None:
            if self.at:
                table = ctypes.cast(self.at, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
                ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(self.at)

    @contextmanager
    def _loudspeaker(what: _Guid) -> Iterator[tuple[_Object, list[_Object]]]:
        """Something that the loudspeaker in use offers, and a list for all that is made with it."""
        begun = _ole.CoInitializeEx(None, 0)
        if begun < 0 and begun != _OTHER_KIND_OF_THREAD:
            raise CannotDo(NO_SPEAKER)
        held: list[_Object] = []
        try:
            devices, device, offered = _Object(held), _Object(held), _Object(held)
            _ole.CoCreateInstance(
                ctypes.byref(_DEVICES), None, _WINDOWS, ctypes.byref(_I_DEVICES), ctypes.byref(devices.at)
            )
            devices.call(4, ctypes.c_int(_OUT), ctypes.c_int(_FOR_ALL), ctypes.byref(device.at))
            device.call(3, ctypes.byref(what), wintypes.DWORD(_WINDOWS), None, ctypes.byref(offered.at))
            yield offered, held
        except OSError as error:
            raise CannotDo(NO_SPEAKER) from error
        finally:
            for one in reversed(held):
                one.let_go()
            if begun >= 0:
                _ole.CoUninitialize()

    def level() -> Level:
        """How loud everything is."""
        with _loudspeaker(_I_LEVEL) as (speaker, _):
            loud, muted = ctypes.c_float(), wintypes.BOOL()
            speaker.call(9, ctypes.byref(loud))
            speaker.call(15, ctypes.byref(muted))
            return Level(round(loud.value * 100), bool(muted.value))

    def set_level(to: Level) -> None:
        with _loudspeaker(_I_LEVEL) as (speaker, _):
            speaker.call(7, ctypes.c_float(_within(to.percent) / 100), None)
            speaker.call(14, wintypes.BOOL(to.muted), None)

    def of_apps() -> dict[str, Level]:
        """How loud each app is that has made a sound since it was started, by the names of their programs."""
        with _loudspeaker(_I_SESSIONS) as (sessions, held):
            return {program: _read(own) for program, own in _each_app(sessions, held)}

    def set_app(program: str, to: Level) -> None:
        with _loudspeaker(_I_SESSIONS) as (sessions, held):
            for name, own in _each_app(sessions, held):
                if name == program:
                    own.call(3, ctypes.c_float(_within(to.percent) / 100), None)
                    own.call(5, wintypes.BOOL(to.muted), None)

    def _each_app(sessions: _Object, held: list[_Object]) -> Iterator[tuple[str, _Object]]:
        them, count = _Object(held), ctypes.c_int()
        sessions.call(5, ctypes.byref(them.at))
        them.call(3, ctypes.byref(count))
        for number in range(count.value):
            one, more, own, pid = _Object(held), _Object(held), _Object(held), wintypes.DWORD()
            them.call(4, ctypes.c_int(number), ctypes.byref(one.at))
            one.call(0, ctypes.byref(_I_SESSION), ctypes.byref(more.at))
            one.call(0, ctypes.byref(_I_OWN_LEVEL), ctypes.byref(own.at))
            more.call(14, ctypes.byref(pid))
            try:
                yield psutil.Process(pid.value).name().lower().removesuffix(".exe"), own
            except psutil.Error:
                continue

    def _read(own: _Object) -> Level:
        loud, muted = ctypes.c_float(), wintypes.BOOL()
        own.call(4, ctypes.byref(loud))
        own.call(6, ctypes.byref(muted))
        return Level(round(loud.value * 100), bool(muted.value))

    def _within(percent: int) -> int:
        return max(0, min(percent, 100))

else:

    def level() -> Level:
        raise CannotDo(NO_SPEAKER)

    def set_level(to: Level) -> None:
        raise CannotDo(NO_SPEAKER)

    def of_apps() -> dict[str, Level]:
        return {}

    def set_app(program: str, to: Level) -> None:
        raise CannotDo(NO_SPEAKER)
