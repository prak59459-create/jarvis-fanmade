"""Reads the page that the user has in front of them in the browser.

Browsers show it to screen readers, whether the user is logged in or not, so
it is read in the same way. Nothing is loaded again and nothing leaves the
computer.
"""

import json

from ..core.hands import CannotDo
from .windows import Window, powershell

# So many letters are read: about three times what the expert gets to see at once.
_MOST = 12_000

# The first look wakes up what the browser keeps for screen readers, so it may take a second one.
_SCRIPT = """
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$type = [Windows.Automation.AutomationElement]::ControlTypeProperty
$document = New-Object Windows.Automation.PropertyCondition($type, [Windows.Automation.ControlType]::Document)
$edit = New-Object Windows.Automation.PropertyCondition($type, [Windows.Automation.ControlType]::Edit)
$window = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]%d)
$text = ''; $title = ''; $address = ''
foreach ($try in 1..12) {
    foreach ($page in $window.FindAll('Descendants', $document)) {
        $pattern = $null
        if ($page.Current.IsOffscreen) { continue }
        if (-not $page.TryGetCurrentPattern([Windows.Automation.TextPattern]::Pattern, [ref]$pattern)) { continue }
        $found = $pattern.DocumentRange.GetText(%d)
        if ($found.Trim().Length -gt $text.Trim().Length) { $text = $found; $title = $page.Current.Name }
    }
    if ($text.Trim().Length -gt 0) { break }
    Start-Sleep -Milliseconds 400
}
$bar = $window.FindFirst('Descendants', $edit)
if ($bar) {
    $pattern = $null
    if ($bar.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$pattern)) {
        $address = $pattern.Current.Value
    }
}
ConvertTo-Json -Compress @{ text = $text; title = $title; address = $address }
"""


def read(browser: Window) -> str:
    """What is written there, with its title and its address. Takes a few seconds."""
    try:
        found = json.loads(powershell(_SCRIPT % (browser.handle, _MOST), 40))
    except ValueError as error:
        raise CannotDo("ページを読めませんでした。") from error
    text = "\n".join(line for line in (row.strip() for row in str(found["text"]).splitlines()) if line)
    if not text:
        raise CannotDo("ページの文章を読めませんでした。絵だけのページか、読ませないブラウザーです。")
    return f"題名: {found['title']}\nアドレス: {found['address']}\n\n{text}"
