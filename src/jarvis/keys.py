"""The keys that JARVIS needs: in the environment, or where Windows keeps passwords.

A key is never written to config.toml or a log. That of an AI service is never shown either.
"""

import ctypes
import os
import sys
from dataclasses import dataclass
from typing import Protocol


class KeyStoreError(Exception):
    """The key can't be kept; the message says why, for the user."""


class Locked(Protocol):
    """Something that takes a key, such as an AI service."""

    @property
    def id(self) -> str: ...

    @property
    def key_variable(self) -> str: ...


@dataclass(frozen=True)
class Lock:
    """Anything else that takes a key."""

    id: str
    key_variable: str


# Where in the environment a key was looked for. No command that JARVIS runs for the user gets to see these.
VARIABLES: set[str] = set()


def find(place: Locked) -> str | None:
    """The key for it. One in the environment comes before the one that Windows keeps."""
    VARIABLES.add(place.key_variable)
    key = os.environ.get(place.key_variable, "").strip()
    return key or _read(_entry(place))


def save(place: Locked, key: str) -> None:
    _write(_entry(place), key)


def forget(place: Locked) -> bool:
    """Deletes the key that Windows keeps; False if there is none."""
    return _delete(_entry(place))


def _entry(place: Locked) -> str:
    # As listed in the Windows Credential Manager.
    return f"JARVIS/{place.id}"


if sys.platform == "win32":
    from ctypes import wintypes

    _GENERIC = 1
    _THIS_COMPUTER = 2
    _NOT_FOUND = 1168

    class _Credential(ctypes.Structure):
        _fields_ = (
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        )

    _windows = ctypes.WinDLL("advapi32", use_last_error=True)
    _windows.CredReadW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(_Credential)),
    )
    _windows.CredReadW.restype = wintypes.BOOL
    _windows.CredWriteW.argtypes = (ctypes.POINTER(_Credential), wintypes.DWORD)
    _windows.CredWriteW.restype = wintypes.BOOL
    _windows.CredDeleteW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD)
    _windows.CredDeleteW.restype = wintypes.BOOL
    _windows.CredFree.argtypes = (ctypes.c_void_p,)
    _windows.CredFree.restype = None

    def _read(entry: str) -> str | None:
        found = ctypes.POINTER(_Credential)()
        if not _windows.CredReadW(entry, _GENERIC, 0, ctypes.byref(found)):
            return None
        try:
            kept = found.contents
            return ctypes.string_at(kept.CredentialBlob, kept.CredentialBlobSize).decode() or None
        finally:
            _windows.CredFree(found)

    def _write(entry: str, key: str) -> None:
        data = key.encode()
        credential = _Credential(
            Type=_GENERIC,
            TargetName=entry,
            CredentialBlobSize=len(data),
            CredentialBlob=ctypes.cast(ctypes.create_string_buffer(data), ctypes.POINTER(ctypes.c_char)),
            Persist=_THIS_COMPUTER,
            UserName="JARVIS",
        )
        if not _windows.CredWriteW(ctypes.byref(credential), 0):
            raise KeyStoreError(
                f"Windows の資格情報に保存できません: {ctypes.FormatError(ctypes.get_last_error())}"
            )

    def _delete(entry: str) -> bool:
        if _windows.CredDeleteW(entry, _GENERIC, 0):
            return True
        if (error := ctypes.get_last_error()) == _NOT_FOUND:
            return False
        raise KeyStoreError(f"Windows の資格情報から消せません: {ctypes.FormatError(error)}")

else:

    def _read(entry: str) -> str | None:
        return None

    def _write(entry: str, key: str) -> None:
        raise KeyStoreError("キーを保存できるのは Windows だけです。")

    def _delete(entry: str) -> bool:
        return False
