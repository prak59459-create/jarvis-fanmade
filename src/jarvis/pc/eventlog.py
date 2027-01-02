"""Reads what Windows has written down about errors, and says what the usual ones mean."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from . import windows

# So many lines are read at most, the newest first.
_MOST = 600
_LETTERS = 300

_SCRIPT = """
$since = [DateTime]::Parse('%s')
Get-WinEvent -FilterHashtable @{ LogName = 'System', 'Application'; Level = 1, 2; StartTime = $since } `
    -MaxEvents %d -ErrorAction SilentlyContinue | ForEach-Object {
        $text = "$($_.Message)"
        [pscustomobject]@{
            source = $_.ProviderName; id = $_.Id; at = $_.TimeCreated.ToString('yyyy-MM-ddTHH:mm:ss')
            said = $text.Substring(0, [Math]::Min($text.Length, 600))
        }
    }
"""

# What comes up often, by where it comes from (without the usual beginning) and its number; 0 stands for any
_MEANS = {
    (
        "Kernel-Power",
        41,
    ): "Windows が正しく終わらないまま、再起動した。停電、電源の長押し、フリーズ、電源ユニットの不調など",
    ("EventLog", 6008): "前回、Windows が正しく終わらないまま、電源が切れた",
    ("WER-SystemErrorReporting", 1001): "ブルースクリーンで再起動した。ドライバーかメモリの不調が多い",
    ("Application Error", 1000): "アプリが異常終了した。最初に出ている名前が、そのアプリ",
    ("Application Hang", 1002): "アプリが反応しなくなって、閉じられた",
    (".NET Runtime", 0): ".NET で作られたアプリの中でエラーが起きた",
    ("SideBySide", 0): "アプリに必要な Visual C++ の部品が足りない。そのアプリを入れ直すと直ることが多い",
    ("disk", 0): "ディスクの読み書きに失敗した。続くようなら、故障の前触れなのでバックアップを取る",
    ("Disk", 0): "ディスクの読み書きに失敗した。続くようなら、故障の前触れなのでバックアップを取る",
    ("Ntfs", 0): "ディスクの中の管理情報が壊れている。chkdsk で調べる",
    ("volmgr", 0): "ブルースクリーンの記録を保存できなかった",
    (
        "WHEA-Logger",
        0,
    ): "CPU・メモリ・PCIe などのハードウェアがエラーを知らせた。オーバークロックや熱、接触不良が多い",
    ("nvlddmkm", 0): "NVIDIA の GPU ドライバーでエラーが起きた。ドライバーの入れ直しで直ることが多い",
    ("Display", 4101): "GPU ドライバーが応答しなくなり、自動で復帰した",
    ("Service Control Manager", 0): "Windows の裏で動くサービスを、開始できなかったか、途中で止まった",
    ("WindowsUpdateClient", 0): "Windows Update で、更新を入れられなかった",
    ("DistributedCOM", 0): "Windows の部品どうしの許可の食い違い。ふつうは害がなく、直さなくてよい",
    ("Schannel", 0): "暗号化した通信を始められなかった。ふつうは相手側の問題で、直さなくてよい",
    ("DNS-Client", 0): "Web サイトの名前からアドレスを調べられなかった",
    ("TPM-WMI", 0): "セキュアブートの更新が、まだ当たっていない。ふつうは害がない",
    ("Kernel-EventTracing", 0): "Windows の記録の仕組みの警告。ふつうは害がない",
    ("ESENT", 0): "Windows の中のデータベースの警告。ふつうは害がない",
    ("Perflib", 0): "性能を測る部品の警告。ふつうは害がない",
}


@dataclass(frozen=True)
class Trouble:
    """The same error, however often it has come up."""

    source: str
    id: int
    count: int
    last: datetime
    said: str
    means: str


def troubles(hours: float) -> list[Trouble]:
    """What has gone wrong lately, the most frequent first. Takes a few seconds."""
    since = datetime.now() - timedelta(hours=hours)
    found: dict[tuple[str, int], list[dict[str, object]]] = {}
    for row in windows.rows(_SCRIPT % (since.isoformat(timespec="seconds"), _MOST), 60):
        found.setdefault((str(row["source"]), int(str(row["id"]))), []).append(row)
    told = []
    for (source, id), rows in found.items():
        # The newest comes first.
        said = " ".join(str(rows[0].get("said") or "").split())
        short = source.removeprefix("Microsoft-Windows-")
        means = _MEANS.get((short, id)) or _MEANS.get((short, 0), "")
        last = datetime.fromisoformat(str(rows[0]["at"]))
        told.append(Trouble(short, id, len(rows), last, said[:_LETTERS], means))
    return sorted(told, key=lambda trouble: (trouble.count, trouble.last), reverse=True)
