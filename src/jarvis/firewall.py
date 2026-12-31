"""Lets the iPad through the firewall of Windows, which keeps everybody out who is not expected."""

import re
import subprocess
import sys

from . import elevated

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
        try:
            code = elevated.powershell(script(program, port, rule), _LIMIT)
        except elevated.Refused as error:
            raise NotOpened(f"{error}許可していません。") from error
        except elevated.NotDone as error:
            raise NotOpened(f"ファイアウォールの設定を変えられません: {error}") from error
        if code:
            raise NotOpened(f"ファイアウォールの設定を変えられませんでした（{code}）。")

else:

    def is_open(port: int, rule: str = _RULE) -> bool:
        """Only Windows keeps the iPad out."""
        return True

    def open_up(port: int, rule: str = _RULE) -> None:
        pass
