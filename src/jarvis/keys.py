"""The API keys for the AI services: in the environment, or where Windows keeps passwords.

A key is never written to config.toml, a log or the screen.
"""

import ctypes
import os
import sys

from .core.cloud import Provider


class KeyStoreError(Exception):
    """The key can't be kept; the message says why, for the user."""


def find(provider: Provider) -> str | None:
    """The key for a service. One in the environment comes before the one that Windows keeps."""
    key = os.environ.get(provider.key_variable, "").strip()
    return key or _read(_entry(provider))


def save(provider: Provider, key: str) -> None:
    _write(_entry(provider), key)


def forget(provider: Provider) -> bool:
    """Deletes the key that Windows keeps; False if there is none."""
    return _delete(_entry(provider))


def _entry(provider: Provider) -> str:
    # As listed in the Windows Credential Manager.
    return f"JARVIS/{provider.id}"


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
        raise KeyStoreError("鍵を保存できるのは Windows だけです。環境変数に入れてください。")

    def _delete(entry: str) -> bool:
        return False
