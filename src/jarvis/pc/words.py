"""What is said about this computer, as far as it takes no AI to understand it.

Only whole sentences count: whatever has one word too many is left to the expert.
"""

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache


class Act(StrEnum):
    # Apps, folders, pages and settings: whichever goes by that name
    OPEN = "open"
    CLOSE = "close"
    KILL = "kill"
    FRONT = "front"
    MINIMISE = "minimise"
    DESKTOP = "desktop"
    # Sound
    LOUDER = "louder"
    LEVEL = "level"
    HOW_LOUD = "how loud"
    MUTE = "mute"
    UNMUTE = "unmute"
    PLAY = "play"
    PAUSE = "pause"
    NEXT = "next"
    PREVIOUS = "previous"
    WHAT_PLAYS = "what plays"
    # The computer itself
    LOCK = "lock"
    SCREEN_OFF = "screen off"
    SCREENSHOT = "screenshot"
    DARK = "dark"
    LIGHT = "light"
    SLEEP = "sleep"
    SHUT_DOWN = "shut down"
    RESTART = "restart"
    STAY_ON = "stay on"
    # The browser
    SEARCH = "search"
    KEYS = "keys"
    # Files
    EMPTY_BIN = "empty bin"
    # How it is doing, and what keeps it busy
    STATE = "state"
    BUSY = "busy"


@dataclass(frozen=True)
class Order:
    act: Act
    # What it is about, as it was said
    what: str = ""
    # By how much, or how much
    value: int | None = None
    # Which one of several: 「Cドライブ」
    which: str = ""


# Keys of the browser, by what they do. The app that is in front gets them.
KEYS: dict[str, tuple[str, ...]] = {
    "新しいタブ": ("ctrl", "t"),
    "タブを閉じる": ("ctrl", "w"),
    "閉じたタブを開き直す": ("ctrl", "shift", "t"),
    "次のタブ": ("ctrl", "tab"),
    "前のタブ": ("ctrl", "shift", "tab"),
    "前のページに戻る": ("alt", "left"),
    "次のページに進む": ("alt", "right"),
    "再読み込み": ("f5",),
    "下にスクロール": ("page down",),
    "上にスクロール": ("page up",),
    "一番上に移動": ("home",),
    "一番下に移動": ("end",),
    "表示を拡大": ("ctrl", "+"),
    "表示を縮小": ("ctrl", "-"),
    "表示を元の大きさに": ("ctrl", "0"),
    "全画面表示": ("f11",),
}

_PLEASE = (
    r"(?:お?いて|とい?て|もらって)?(?:ください|下さい|くれる|くれない|くれ|くれますか|もらえる|もらえますか|もらえない|もらえませんか"
    r"|ほしい|欲しい|ほしいです|ちょうだい|頂戴|ね|よ|よろしく|お願い|お願いします)*"
)
# 「開いて」, 「開いといて」, 「開いてください」
_TE = rf"(?:[てで]{_PLEASE}|と(?:い)?て{_PLEASE})"
_DO = rf"(?:し{_TE}|を?お願い(?:します)?|する|)"
_PC = r"(?:この)?(?:パソコン|pc|ピーシー|ウィンドウズ|windows|コンピューター?)"
_MY = rf"(?:{_PC}の)?"
_TWICE = r"(?:もう)?(?:ちょっと|少し|すこし|もっと|さらに|もう少し|かなり|ぐっと|だいぶ)?"
_NUMBER = r"(?P<value>\d{1,3})(?:%|パーセント)?"
_SOUND = r"(?:音量|ボリューム|音|サウンド)"
_MUSIC = r"(?:音楽|曲|動画|ビデオ|映像|bgm|ビージーエム|再生|歌|ラジオ|ポッドキャスト|ユーチューブ|youtube|スポティファイ|spotify)"
_SCREEN = r"(?:画面|モニター?|ディスプレイ)"
_PAGE = r"(?:ページ|画面|タブ|ブラウザー?|サイト)"
_ALL = r"(?:全部|すべて|全て|ぜんぶ)"

_ORDERS: list[tuple[Act, str]] = [
    # Before what opens and closes, because these say the same of something that is no app
    (Act.KEYS, rf"(?P<新しいタブ>(?:新しい|新規)タブを?(?:開[いけ]|出し|作っ|追加し){_TE})"),
    (
        Act.KEYS,
        rf"(?P<閉じたタブを開き直す>(?:さっき)?閉じたタブを(?:もう一度)?(?:開[いけ]|開き直し|戻し|復元し){_TE})",
    ),
    (Act.KEYS, rf"(?P<タブを閉じる>(?:今の|この|開いてる)?タブを?(?:閉じ|消し){_TE})"),
    (
        Act.KEYS,
        rf"(?P<次のタブ>(?:次|隣|となり|右)のタブ(?:を|に|へ)?(?:開[いけ]|移動し|切り替え|行っ|見せ|し){_TE})",
    ),
    (
        Act.KEYS,
        rf"(?P<前のタブ>(?:前|左|ひとつ前|一つ前)のタブ(?:を|に|へ)?(?:開[いけ]|移動し|切り替え|戻っ|戻し|行っ|見せ|し){_TE})",
    ),
    (
        Act.KEYS,
        rf"(?P<前のページに戻る>(?:(?:ひとつ|一つ|1つ)?前の{_PAGE}(?:に|へ)|{_PAGE}を)(?:戻っ|戻し){_TE})",
    ),
    (
        Act.KEYS,
        rf"(?P<次のページに進む>(?:(?:ひとつ|一つ|1つ)?(?:次|先)の{_PAGE}(?:に|へ)|{_PAGE}を)(?:進ん|進め|行っ){_TE})",
    ),
    (Act.KEYS, rf"(?P<再読み込み>(?:(?:今の|この)?{_PAGE}を?)?(?:更新|再読み込み|リロード){_DO})"),
    (
        Act.KEYS,
        rf"(?P<一番上に移動>(?:{_PAGE}の)?(?:一番|いちばん)上(?:に|まで|へ)(?:戻っ|戻し|行っ|移動し|スクロールし){_TE})",
    ),
    (
        Act.KEYS,
        rf"(?P<一番下に移動>(?:{_PAGE}の)?(?:一番|いちばん)下(?:に|まで|へ)(?:行っ|移動し|スクロールし){_TE})",
    ),
    (
        Act.KEYS,
        rf"(?P<下にスクロール>{_TWICE}(?:{_PAGE}を)?下に?(?:スクロール{_DO}|送っ{_TE}|動かし{_TE})|スクロール{_DO})",
    ),
    (Act.KEYS, rf"(?P<上にスクロール>{_TWICE}(?:{_PAGE}を)?上に?(?:スクロール{_DO}|戻し{_TE}|動かし{_TE}))"),
    (
        Act.KEYS,
        rf"(?P<表示を拡大>{_TWICE}(?:(?:{_PAGE}|文字|表示|字)の?(?:文字)?を)(?:拡大し|大きくし){_TE})",
    ),
    (
        Act.KEYS,
        rf"(?P<表示を縮小>{_TWICE}(?:(?:{_PAGE}|文字|表示|字)の?(?:文字)?を)(?:縮小し|小さくし){_TE})",
    ),
    (
        Act.KEYS,
        rf"(?P<表示を元の大きさに>(?:{_PAGE}|文字|表示|字)の?(?:文字)?(?:の?大きさ)?を元(?:の大きさ)?に戻し{_TE})",
    ),
    (
        Act.KEYS,
        rf"(?P<全画面表示>(?:全画面|フルスクリーン)(?:表示)?(?:に)?(?:{_DO}|切り替え{_TE})|(?:全画面|フルスクリーン)(?:表示)?を(?:やめ|解除し|終わっ){_TE})",
    ),
    (Act.LOCK, rf"(?:{_SCREEN}|{_PC})を?ロック{_DO}"),
    (Act.SCREEN_OFF, rf"{_MY}{_SCREEN}を?(?:消し|切っ|オフにし){_TE}"),
    (
        Act.SCREENSHOT,
        rf"{_MY}(?:スクリーンショット|スクショ|{_SCREEN}の?(?:写真|キャプチャー?))を?(?:撮っ|とっ|取っ|し){_TE}",
    ),
    (
        Act.DARK,
        rf"(?:{_PC}|{_SCREEN})?(?:を|の色を)?(?:ダークモード|ダークテーマ|黒い(?:画面|テーマ)|暗い(?:テーマ|色))に(?:し|切り替え|変え){_TE}",
    ),
    (
        Act.LIGHT,
        rf"(?:{_PC}|{_SCREEN})?(?:を|の色を)?(?:ライトモード|ライトテーマ|白い(?:画面|テーマ)|明るい(?:テーマ|色))に(?:し|切り替え|変え){_TE}"
        rf"|ダークモードを(?:やめ|解除し|オフにし|切っ){_TE}",
    ),
    (
        Act.STAY_ON,
        rf"(?:シャットダウン|再起動)(?:を|は)?(?:やめ|中止し|中止|キャンセルし|キャンセル|取り消し|取りやめ){_TE}?",
    ),
    (Act.SLEEP, rf"(?:{_PC}を?)?スリープ(?:モード)?(?:(?:に|さ)?(?:し|せ|入っ){_TE}|{_DO})"),
    (
        Act.SHUT_DOWN,
        rf"(?:{_PC}を?)?シャットダウン{_DO}|{_PC}(?:の電源)?を?(?:落とし|切っ|消し|オフにし){_TE}|{_PC}の電源オフ",
    ),
    (Act.RESTART, rf"{_PC}を?(?:再起動|リスタート|リブート){_DO}|(?:再起動|リスタート|リブート)し{_TE}"),
    # Sound. An app of its own is named first: 「ディスコードの音量を下げて」
    (Act.UNMUTE, rf"(?:(?P<what>.+?)の)?(?:ミュート|消音)を?(?:解除し|やめ|外し|オフにし|切っ){_TE}"),
    (Act.UNMUTE, rf"(?:(?P<what>.+?)の)?音を(?:出し|戻し|付け|つけ){_TE}"),
    (Act.MUTE, rf"(?:(?P<what>.+?)を)?(?:ミュート|消音)(?:に)?{_DO}"),
    (Act.MUTE, rf"(?:(?P<what>.+?)の)?音を(?:消し|切っ|止め){_TE}"),
    (Act.LEVEL, rf"(?:(?P<what>.+?)の)?{_SOUND}を?{_NUMBER}(?:に|まで)(?:し|下げ|上げ|設定し|変え){_TE}"),
    (
        Act.LEVEL,
        rf"(?:(?P<what>.+?)の)?{_SOUND}を?(?P<most>最大|マックス|max|全開)(?:に|まで)(?:し|上げ){_TE}",
    ),
    (Act.LEVEL, rf"(?:(?P<what>.+?)の)?{_SOUND}を?(?P<half>半分)(?:に|まで)(?:し|下げ|上げ){_TE}"),
    (
        Act.LOUDER,
        rf"(?:(?P<what>.+?)の)?{_SOUND}を?(?P<by>{_TWICE})(?P<up>上げ|大きくし|アップし|でかくし|アップ){_TE}?",
    ),
    (
        Act.LOUDER,
        rf"(?:(?P<what>.+?)の)?{_SOUND}を?(?P<by>{_TWICE})(?:下げ|小さくし|ダウンし|絞っ|落とし|ダウン){_TE}?",
    ),
    (Act.LOUDER, rf"(?P<by>{_TWICE}){_SOUND}を(?P<up>上げ|大きくし|アップし){_TE}"),
    (Act.LOUDER, rf"(?P<by>{_TWICE}){_SOUND}を(?:下げ|小さくし|ダウンし){_TE}"),
    (
        Act.HOW_LOUD,
        r"(?:今の)?(?:(?P<what>.+?)の)?(?:音量|ボリューム)(?:は|って)?(?:今|いま)?(?:いくつ|どれ[くぐ]らい|何%|何パーセント)?(?:です)?か?",
    ),
    # What plays
    (
        Act.PAUSE,
        rf"{_MY}(?:今の|この|流れてる)?{_MUSIC}(?:を|の再生を)?(?:一時停止し|止め|とめ|ストップし|停止し|ポーズし|一旦止め){_TE}"
        rf"|{_MY}{_MUSIC}を?(?:一時停止|停止|ストップ)|一時停止{_DO}",
    ),
    (
        Act.PLAY,
        rf"{_MY}(?:今の|この)?{_MUSIC}(?:を|の続きを)?(?:再生し|再開し|かけ|流し|つづけ|続け){_TE}|(?:続き(?:を|から)?)?再生(?:を再開)?{_DO}",
    ),
    (
        Act.NEXT,
        rf"{_MY}(?:次|つぎ)の?(?:曲|トラック|動画|歌)(?:に|へ|を)?(?:(?:し|行っ|進め|飛ばし|飛ばっ|かけ|再生し|変え|流し){_TE})?"
        rf"|(?:今の|この)?曲を?(?:飛ばし|スキップし|変え){_TE}|スキップ{_DO}",
    ),
    (
        Act.PREVIOUS,
        rf"{_MY}(?:ひとつ|一つ|1つ)?(?:前|まえ)の?(?:曲|トラック|動画|歌)(?:に|へ|を)?(?:(?:し|戻し|戻っ|かけ|再生し|変え|流し){_TE})?",
    ),
    (
        Act.WHAT_PLAYS,
        rf"(?:今|いま)?(?:{_PC}で)?(?:流れて|かかって|再生して|聴いて|聞いて|鳴って)い?る(?:この)?(?:曲|歌|音楽|の|やつ)(?:の(?:名前|タイトル))?(?:は|って)?"
        rf"(?:何|なに|なん|誰|だれ|誰の曲)?(?:て曲|ていう曲|という曲)?(?:です|だっけ|だろう)?(?:か|の|かな)?"
        rf"|(?:今の|この)曲(?:の(?:名前|タイトル))?(?:は|って)?(?:何|なに|なん|誰の曲)(?:て曲|ていう曲|という曲)?(?:です|だっけ|だろう)?(?:か|の|かな)?"
        rf"|(?:今の|この|流れてる)曲の(?:名前|タイトル)(?:は|って|を?教え{_TE})",
    ),
    (
        Act.EMPTY_BIN,
        rf"(?:{_PC}の)?(?:ごみ|ゴミ)箱(?:の中身?)?を?(?:空に?し|空っぽにし|カラにし|からにし|掃除し|きれいにし|捨て){_TE}",
    ),
    # Windows
    (
        Act.DESKTOP,
        rf"(?:{_ALL}の)?ウィンドウを{_ALL}?(?:最小化し|しまっ|隠し|片付け){_TE}|{_ALL}最小化{_DO}|デスクトップを(?:見せ|表示し|出し){_TE}",
    ),
    (Act.KILL, rf"(?P<what>.+?)を?(?:強制終了{_DO}|強制的に(?:終了し|閉じ|落とし|止め){_TE}|キル{_DO})"),
    (Act.MINIMISE, rf"(?P<what>.+?)を?(?:最小化{_DO}|しまっ{_TE}|隠し{_TE})"),
    (
        Act.FRONT,
        rf"(?P<what>.+?)(?:(?:を|の画面を)(?:一番)?(?:手?前に|前面に|最前面に)(?:出し|表示し|持ってき|もってき|し)|(?:に|へ)(?:切り替え|移っ|移動し|戻っ)){_TE}",
    ),
    (
        Act.OPEN,
        rf"(?P<what>.+?)(?:を|の画面を)?(?:開[いけ]|ひらい|起動し|立ち上げ|立ちあげ|たちあげ|出し|表示し|スタートし|実行し|見せ|つけ){_TE}",
    ),
    (Act.OPEN, r"(?P<what>.+?)を?(?:起動|開く)"),
    (Act.CLOSE, rf"(?P<what>.+?)を?(?:閉じ|とじ|終了し|終わらせ|落とし|消し|切っ|しめ|閉め){_TE}"),
    (Act.CLOSE, r"(?P<what>.+?)を?(?:終了|閉じる)"),
]
_READ = [(act, re.compile(pattern)) for act, pattern in _ORDERS]

# How the computer is doing. Which part is meant, the word itself says.
PARTS = {
    "cpu": "cpu|シーピーユー|プロセッサー?",
    "gpu": "gpu|ジーピーユー|グラボ|グラフィックボード|グラフィック|ビデオメモリ|vram|ブイラム",
    "memory": "メモリー?|ram|ラム",
    "disk": r"(?:[a-z]ドライブ|ディスク|ストレージ|ハードディスク|hdd|ssd)(?:の(?:空き)?(?:容量|空き))?|空き容量|容量",
    "battery": "バッテリー?|電池(?:残量)?|充電",
    "network": r"ネットワーク|インターネット|ネット|wi-?fi|ワイファイ|回線|通信|lan",
    "address": r"ipアドレス|アイピーアドレス|ローカルip",
    "uptime": r"起動時間|稼働時間|(?:何時間|どれ[くぐ]らい)(?:つけっぱなし|つけてる|動いてる|起動して)",
    "all": r"調子|状態|様子|具合|負荷|スペック|コンディション",
}
_OF_IT = r"(?:の(?:使用率|使用量|負荷|温度|状態|状況|残量|残り|空き|空き容量|速度|速さ|接続|調子|具合))?"
_ASKS = (
    r"(?:は|が|って|を|の|も|に|、)*(?:今|いま|現在)?(?:どう|どんな感じ|どれ[くぐ]らい|どの[くぐ]らい|何%|何パーセント|何度|何ギガ|何gb|いくつ|いくら|大丈夫|問題ない|繋がって|つながって)?"
    r"(?:なって|残って|使って|空いて|あいて|ある|足りて|余って)?(?:い?る|い?ます)?(?:です)?(?:か|の|かな|っけ|だっけ)*"
    rf"(?:を?(?:教え|見せ|調べ|確認し|見|チェックし|言っ){_TE})?"
)
_STATE = [
    (part, re.compile(rf"{_MY}(?:今の|現在の)?(?P<what>{words}){_OF_IT}{_ASKS}"))
    for part, words in PARTS.items()
]
_USES = r"(?:を(?:一番|いちばん|たくさん|多く)?(?:使って|食って|くって|消費して)い?る)"
_BUSY = re.compile(
    rf"(?:今|いま)?(?:何|なに|どのアプリ|どれ)が(?:一番|いちばん)?(?:重い|重たい|重くしてる|(?P<what>cpu|メモリー?){_USES})(?:の|ん)?(?:です)?か?"
    rf"|(?:今|いま)?(?:一番|いちばん)?(?P<uses>cpu|メモリー?){_USES}(?:アプリ|の|やつ|プログラム|ソフト)(?:は|って)?(?:何|なに|なん|どれ)?(?:です)?か?"
)
# 「パソコンの調子」 is about the computer. 「調子はどう」 is a greeting.
_NEEDS_THE_PC = ("all", "network", "battery", "uptime")

_STEPS = {
    "ちょっと": 5,
    "少し": 5,
    "すこし": 5,
    "もう少し": 5,
    "かなり": 20,
    "ぐっと": 20,
    "だいぶ": 20,
    "もっと": 15,
    "さらに": 15,
}
_STEP = 10

# What a browser is asked to look for
_LOOK = rf"(?:検索し|調べ|探し|さがし|ググっ|見つけ){_TE}"
_SEARCH = [
    re.compile(
        rf"(?P<site>[^\s「」]{{1,12}}?)(?:で|から|の中で)[\s、]*[「『]?(?P<what>.+?)[」』]?(?:について|に関して|のこと)?を?{_LOOK}"
    ),
    re.compile(
        rf"[「『]?(?P<what>.+?)[」』]?(?:について|に関して|のこと)?を?[\s、]*(?P<site>[^\s「」を]{{1,12}}?)で{_LOOK}"
    ),
]


@lru_cache(64)
def read(text: str) -> Order | None:
    """What is wanted of the computer, if that is all that is said."""
    said = unicodedata.normalize("NFKC", text).strip().rstrip("。、.!！?？").strip()
    squeezed = re.sub(r"[\s、,]+", "", said).lower()
    if not squeezed or len(said) > 80:
        return None
    for part, asked in _STATE:
        found = asked.fullmatch(squeezed)
        if found and (part not in _NEEDS_THE_PC or _is_about_it(squeezed, part)):
            return Order(Act.STATE, part, which=found["what"])
    if found := _BUSY.fullmatch(squeezed):
        by_memory = "メモリ" in (found["what"] or found["uses"] or "")
        return Order(Act.BUSY, "memory" if by_memory else "cpu")
    for act, pattern in _READ:
        if found := pattern.fullmatch(squeezed):
            return _order(
                act, {name: value for name, value in found.groupdict().items() if value is not None}
            )
    return None


def searched(text: str) -> tuple[str, str] | None:
    """What to look for and where: 「ユーチューブで猫の動画を検索して」. Whether that is a place, others know."""
    said = unicodedata.normalize("NFKC", text).strip().rstrip("。、.!！").strip()
    for pattern in _SEARCH:
        if found := pattern.fullmatch(said):
            return found["what"].strip(), found["site"]
    return None


def _order(act: Act, said: dict[str, str]) -> Order:
    what = said.get("what", "")
    if act is Act.KEYS:
        return Order(act, next(iter(said)))
    if act is Act.LEVEL:
        return Order(
            act, what, 100 if "most" in said else 50 if "half" in said else min(int(said["value"]), 100)
        )
    if act is Act.LOUDER:
        step = next((step for word, step in _STEPS.items() if word in said.get("by", "")), _STEP)
        return Order(act, what, step if "up" in said else -step)
    return Order(act, what)


def _is_about_it(squeezed: str, part: str) -> bool:
    """These words are about other things as well, so the computer has to be named, or the question to be plain."""
    if re.match(_PC, squeezed):
        return True
    return part in ("network", "battery") and bool(
        re.search(r"残量|残り|つなが|繋が|状態|状況|速度|回線|接続", squeezed)
    )
