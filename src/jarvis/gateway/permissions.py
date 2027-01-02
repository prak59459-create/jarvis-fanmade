"""What JARVIS may do just like that, what takes a yes of the user each time, and what it never does."""

from dataclasses import dataclass

from ..core.hands import Leave

_ANY = (Leave.GIVEN, Leave.ASK, Leave.REFUSED)
# What can't be undone, or lets something out or somebody in, is never done without a yes.
_ASKED = (Leave.ASK, Leave.REFUSED)


@dataclass(frozen=True)
class Permission:
    # As it is called in [allow] of config.toml
    id: str
    name: str
    about: str
    choices: tuple[Leave, ...] = _ANY


PERMISSIONS = (
    Permission("home", "家電", "照明・エアコン・カーテン・テレビなどの操作と、シーン"),
    Permission("locks", "鍵とガレージ", "鍵・ガレージ・門を開ける（閉めるのは「家電」）", _ASKED),
    Permission(
        "apps", "アプリと画面", "アプリの起動と終了、ウィンドウ、ブラウザー、音量、音楽、画面のロック"
    ),
    Permission(
        "files",
        "ファイル",
        "ファイルを読む・作る・移す・整理する（上書きと、10 個より多く移すときは、いつも確認）",
    ),
    Permission("delete", "ファイルの削除", "ファイルをごみ箱に入れる、ごみ箱を空にする", _ASKED),
    Permission("settings", "Windows の設定", "ダークモードなど、Windows の設定を変える", _ASKED),
    Permission("power", "電源", "シャットダウン、再起動、スリープ"),
    Permission("commands", "コマンドの実行", "コマンドやプログラムのファイルを実行する", _ASKED),
)

WORDS = {Leave.GIVEN: "確認しない", Leave.ASK: "毎回確認する", Leave.REFUSED: "しない"}
