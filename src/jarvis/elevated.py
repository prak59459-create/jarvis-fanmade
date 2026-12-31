"""Has something done with the rights of an administrator. Windows asks the user each time."""

import base64
import ctypes
import subprocess
import sys


class NotDone(Exception):
    """It was not done; the message says why, for the user."""


class Refused(NotDone):
    """The user has said no to Windows."""


if sys.platform == "win32":
    from ctypes import wintypes

    _HIDDEN = 0
    _KEEP_THE_PROCESS = 0x40
    _REFUSED = 1223
    _OVER = 0

    class _Start(ctypes.Structure):
        _fields_ = (
            ("cbSize", wintypes.DWORD),
            ("fMask", ctypes.c_ulong),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIconOrMonitor", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        )

    _shell = ctypes.WinDLL("shell32", use_last_error=True)
    _shell.ShellExecuteExW.argtypes = (ctypes.POINTER(_Start),)
    _shell.ShellExecuteExW.restype = wintypes.BOOL
    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    _kernel.WaitForSingleObject.restype = wintypes.DWORD
    _kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    _kernel.CloseHandle.argtypes = (wintypes.HANDLE,)

    def run(program: str, arguments: list[str], limit: float) -> int:
        """Runs a program, and returns the code with which it ended."""
        start = _Start(
            cbSize=ctypes.sizeof(_Start),
            fMask=_KEEP_THE_PROCESS,
            lpVerb="runas",
            lpFile=program,
            lpParameters=subprocess.list2cmdline(arguments),
            nShow=_HIDDEN,
        )
        if not _shell.ShellExecuteExW(ctypes.byref(start)):
            error = ctypes.get_last_error()
            if error == _REFUSED:
                raise Refused("Windows の確認で「いいえ」が選ばれました。")
            raise NotDone(ctypes.FormatError(error))
        try:
            if _kernel.WaitForSingleObject(start.hProcess, round(limit * 1000)) != _OVER:
                raise NotDone("終わりません。")
            code = wintypes.DWORD()
            _kernel.GetExitCodeProcess(start.hProcess, ctypes.byref(code))
        finally:
            _kernel.CloseHandle(start.hProcess)
        return code.value

else:

    def run(program: str, arguments: list[str], limit: float) -> int:
        raise NotDone("管理者の権限を使えるのは Windows だけです。")


def powershell(script: str, limit: float) -> int:
    """The same for a few lines of PowerShell."""
    text = base64.b64encode(script.encode("utf-16-le")).decode()
    return run(
        "powershell.exe",
        ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", text],
        limit,
    )
