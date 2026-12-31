"""Lets the iPad through the firewall of Windows, which keeps everybody out who is not expected."""

import base64
import ctypes
import re
import subprocess
import sys

# As it is listed in the settings of the firewall.
_RULE = "JARVIS (iPad)"
_LIMIT = 120.0


class NotOpened(Exception):
    """The firewall stays as it is; the message says why, for the user."""


# Windows asks about every program that wants to be reached. Whoever has clicked it away has blocked the
# program for good, whatever other rules say, so that has to go. It takes the code of the iPad to get in,
# so it may as well be a network that Windows calls public: that is what it calls most of them at home.
_OPEN = """
$ErrorActionPreference = 'Stop'
$ours = Get-NetFirewallApplicationFilter -Program '{program}' -ErrorAction SilentlyContinue
if ($ours) {{
    $ours | Get-NetFirewallRule | Where-Object {{ $_.Direction -eq 'Inbound' -and $_.Action -eq 'Block' }} |
        Remove-NetFirewallRule
}}
Get-NetFirewallRule -DisplayName '{rule}' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName '{rule}' -Direction Inbound -Action Allow -Protocol TCP -LocalPort {port} `
    -RemoteAddress LocalSubnet -Profile Any | Out-Null
"""


def script(program: str, port: int, rule: str = _RULE) -> str:
    """What has to be done with the rights of an administrator."""
    return _OPEN.format(program=program.replace("'", "''"), rule=rule, port=port)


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

    def is_open(port: int, rule: str = _RULE) -> bool:
        """Whether JARVIS has been let through at this port."""
        try:
            told = subprocess.run(
                ["netsh", "advfirewall", "firewall", "show", "rule", f"name={rule}"],
                capture_output=True,
                timeout=10,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        # It is told in the language of Windows, but a number is a number.
        return told.returncode == 0 and re.search(rb"\b%d\b" % port, told.stdout) is not None

    def open_up(port: int, rule: str = _RULE) -> None:
        """Windows asks the user whether that is all right. Raises NotOpened if it is not."""
        # What listens is not the program in .venv, which only starts the real one.
        program = str(getattr(sys, "_base_executable", sys.executable))
        text = script(program, port, rule).encode("utf-16-le")
        start = _Start(
            cbSize=ctypes.sizeof(_Start),
            fMask=_KEEP_THE_PROCESS,
            lpVerb="runas",
            lpFile="powershell.exe",
            lpParameters="-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand "
            + base64.b64encode(text).decode(),
            nShow=_HIDDEN,
        )
        if not _shell.ShellExecuteExW(ctypes.byref(start)):
            error = ctypes.get_last_error()
            if error == _REFUSED:
                raise NotOpened("Windows の確認で「いいえ」が選ばれたので、許可していません。")
            raise NotOpened(f"ファイアウォールの設定を始められません: {ctypes.FormatError(error)}")
        try:
            if _kernel.WaitForSingleObject(start.hProcess, round(_LIMIT * 1000)) != _OVER:
                raise NotOpened("ファイアウォールの設定が終わりません。")
            code = wintypes.DWORD()
            _kernel.GetExitCodeProcess(start.hProcess, ctypes.byref(code))
        finally:
            _kernel.CloseHandle(start.hProcess)
        if code.value:
            raise NotOpened(f"ファイアウォールの設定を変えられませんでした（{code.value}）。")

else:

    def is_open(port: int, rule: str = _RULE) -> bool:
        """Only Windows keeps the iPad out."""
        return True

    def open_up(port: int, rule: str = _RULE) -> None:
        pass
