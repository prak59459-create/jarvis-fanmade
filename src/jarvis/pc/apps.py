"""The apps that this computer has, and what the user calls them."""

import difflib
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

import psutil

from ..core.hands import CannotDo
from ..core.text import fold
from . import windows
from .windows import Window


@dataclass(frozen=True)
class App:
    # As Windows knows it in its folder of all apps
    id: str
    name: str


# What an app may be called besides its own name. The first word is how it is found among all that there are; the
# others are how it is said, and how speech recognition writes that.
_SAID = """
google chrome: クローム, グーグルクローム, chrome, クロム
microsoft edge: エッジ, マイクロソフトエッジ, edge
firefox: ファイアフォックス, ファイヤーフォックス, 火狐
brave: ブレイブ
opera: オペラ
vivaldi: ヴィヴァルディ, ビバルディ
メモ帳: ノートパッド, notepad
notepad: メモ帳, ノートパッド
電卓: 計算機, calculator
calculator: 電卓, 計算機
ペイント: paint
paint: ペイント
エクスプローラー: ファイルエクスプローラー, エクスプローラ, file explorer
file explorer: エクスプローラー, ファイルエクスプローラー, エクスプローラ
設定: windowsの設定, パソコンの設定, pcの設定, settings
settings: 設定, windowsの設定, パソコンの設定, pcの設定
タスク マネージャー: タスクマネージャ, task manager
task manager: タスクマネージャー, タスクマネージャ
コントロール パネル: control panel
control panel: コントロールパネル
ターミナル: windowsターミナル, terminal
terminal: ターミナル, windowsターミナル
コマンド プロンプト: cmd, command prompt
command prompt: コマンドプロンプト, cmd
windows powershell: パワーシェル, powershell
カメラ: camera
camera: カメラ
フォト: 写真アプリ, photos
photos: フォト, 写真アプリ
クロック: 時計, clock
clock: 時計, クロック
snipping tool: スニッピングツール, 切り取りツール
excel: エクセル
word: ワード
powerpoint: パワーポイント, パワポ
outlook: アウトルック
onenote: ワンノート
teams: チームズ, マイクロソフトチームズ
visual studio code: vscode, vsコード, ブイエスコード, ビジュアルスタジオコード
visual studio: ビジュアルスタジオ
cursor: カーソル
discord: ディスコード, ディスコ
slack: スラック
line: ライン
zoom: ズーム
skype: スカイプ
steam: スチーム, スティーム
epic games launcher: エピック, エピックゲームズ, エピックゲームズランチャー
minecraft launcher: マインクラフト, マイクラ, minecraft
roblox player: ロブロックス, roblox
roblox studio: ロブロックススタジオ
battle.net: バトルネット
riot client: ライアット, valorant, ヴァロラント, バロラント
league of legends: リーグオブレジェンド, lol
apex legends: エーペックス, apex
spotify: スポティファイ
itunes: アイチューンズ
apple music: アップルミュージック
vlc media player: ブイエルシー, vlc
obs studio: オービーエス, obs
blender: ブレンダー
unity hub: ユニティ, ユニティハブ, unity
photoshop: フォトショップ, フォトショ
illustrator: イラストレーター, イラレ
premiere pro: プレミアプロ, プレミア
after effects: アフターエフェクツ, アフターエフェクト
davinci resolve: ダヴィンチリゾルブ, ダビンチリゾルブ, ダビンチ, davinci
clip studio: クリップスタジオ, クリスタ
gimp: ギンプ
audacity: オーダシティ
notion: ノーション
obsidian: オブシディアン
chatgpt: チャットgpt, チャットジーピーティー
claude: クロード
kindle: キンドル
7-zip: セブンジップ, 7zip
"""
_OTHER_NAMES: dict[str, list[str]] = {}
for _line in _SAID.strip().splitlines():
    _found_as, _said_as = _line.split(": ")
    for _word in (_found_as, *_said_as.split(", ")):
        _OTHER_NAMES.setdefault(fold(_word), []).append(fold(_found_as))

# These come with an app, and nobody means them.
_NOT_THE_APP = re.compile(
    r"アンインスト|削除|uninstall|ヘルプ|help|readme|マニュアル|manual|license|ライセンス|website|webサイト",
    re.I,
)
_NAMING = re.compile(
    r"(?:という|っていう)?(?:の)?(?:アプリ|ソフト|アプリケーション|プログラム|ウィンドウ|画面)$|^(?:アプリの|ソフトの)"
)
# So long the list of all apps is taken for true.
_FRESH = 600.0
_ALL = "Get-StartApps | Select-Object Name, AppID"


class Apps:
    """All that is in the Start menu."""

    def __init__(self, look: Callable[[str], Iterable[dict[str, Any]]] = windows.rows) -> None:
        self._look = look
        self._all: list[App] = []
        self._at = float("-inf")

    @property
    def all(self) -> list[App]:
        """As they were at the last look."""
        return self._all

    def look(self) -> None:
        """Takes about a second."""
        found = [App(str(row.get("AppID") or ""), str(row.get("Name") or "")) for row in self._look(_ALL)]
        self._all = [app for app in found if app.id and app.name]
        self._at = time.monotonic()

    @property
    def is_old(self) -> bool:
        return time.monotonic() - self._at > _FRESH

    def find(self, said: str) -> App | None:
        """The app that is called so."""
        named = [(fold(app.name), app) for app in self._all if not _NOT_THE_APP.search(app.name)]
        for wanted in _names(said):
            for fits in (_same, _begins, _has):
                if found := [pair for pair in named if fits(pair[0], wanted)]:
                    return min(found, key=lambda pair: len(pair[0]))[1]
        return None

    def like(self, said: str, count: int = 8) -> list[str]:
        """The names that come closest, for somebody who has to choose one."""
        names = {fold(app.name): app.name for app in self._all}
        return [names[name] for name in difflib.get_close_matches(fold(said), names, count, 0.4)]

    def named(self, id: str) -> str:
        """What the user calls an app of which only the id is known. A player may give the name of its program."""
        found = next((app.name for app in self._all if app.id == id), None)
        if found is None:
            program = fold(re.split(r"[\\/]", id)[-1].removesuffix(".exe").split("!")[-1])
            app = self.find(program) if program else None
            found = app.name if app else re.sub(r"\.exe$", "", re.split(r"[\\/!]", id)[-1])
        return found


def without_the_word_for_it(said: str) -> str:
    """「メモ帳アプリ」 and 「Chromeのウィンドウ」 name nothing else than 「メモ帳」 and 「Chrome」."""
    return _NAMING.sub("", said.strip()).strip() or said.strip()


def _names(said: str) -> list[str]:
    """How it could be called in the list of all apps, folded."""
    word = fold(without_the_word_for_it(said))
    return list(dict.fromkeys([word, *_OTHER_NAMES.get(word, ())])) if word else []


def _same(name: str, wanted: str) -> bool:
    return name == wanted


def _begins(name: str, wanted: str) -> bool:
    return name.startswith(wanted) and len(wanted) >= 3


def _has(name: str, wanted: str) -> bool:
    return wanted in name and len(wanted) >= 4


# What is open


def belongs(window: Window, said: str, app: App | None = None) -> bool:
    """Whether this is a window of what the user calls so."""
    names = _names(said) + ([fold(app.name)] if app else [])
    maker, program, title = fold(window.maker), fold(window.program), fold(window.title)
    # Most programs put their names at the end: 「メモ.txt - メモ帳」
    last = fold(re.split(r"\s[-–—|]\s", window.title)[-1])
    return any(
        name in (maker, program, last, title)
        or (len(name) >= 4 and (name in maker or name in last or (len(maker) >= 4 and maker in name)))
        for name in names
    )


def programs(said: str) -> list[psutil.Process]:
    """What runs under this name, with or without a window."""
    names = _names(said)
    found = []
    for process in psutil.process_iter(["name"]):
        program = fold((process.info["name"] or "").lower().removesuffix(".exe"))
        if program and any(program == name or program == name.split(".")[0] for name in names):
            found.append(process)
    return found


def kill(processes: Iterable[psutil.Process]) -> int:
    """Ends them on the spot. Returns how many are gone."""
    processes = list(processes)
    for process in processes:
        try:
            process.terminate()
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied as error:
            raise CannotDo("このアプリは、管理者の権限がないと終了できません。") from error
    gone, _ = psutil.wait_procs(processes, timeout=5)
    return len(gone)
