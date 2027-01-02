"""What is said about the computer, as far as it takes no AI."""

import pytest

from jarvis.pc import sites
from jarvis.pc.words import KEYS, Act, Order, read, searched


@pytest.mark.parametrize(
    ("said", "act", "what"),
    [
        ("メモ帳を開いて", Act.OPEN, "メモ帳"),
        ("クロームを起動してください。", Act.OPEN, "クローム"),
        ("ディスコード立ち上げて", Act.OPEN, "ディスコード"),
        ("Visual Studio Code を開いてくれる？", Act.OPEN, "visualstudiocode"),
        ("ダウンロードフォルダを開いて", Act.OPEN, "ダウンロードフォルダ"),
        ("Wi-Fiの設定を開いて", Act.OPEN, "wi-fiの設定"),
        ("クロームを閉じて", Act.CLOSE, "クローム"),
        ("メモ帳を終了して", Act.CLOSE, "メモ帳"),
        ("ゲームを強制終了して", Act.KILL, "ゲーム"),
        ("Chromeを前に出して", Act.FRONT, "chrome"),
        ("ディスコードに切り替えて", Act.FRONT, "ディスコード"),
        ("エクセルを最小化して", Act.MINIMISE, "エクセル"),
        ("全部のウィンドウを最小化して", Act.DESKTOP, ""),
        ("デスクトップを見せて", Act.DESKTOP, ""),
        ("新しいタブを開いて", Act.KEYS, "新しいタブ"),
        ("閉じたタブを開いて", Act.KEYS, "閉じたタブを開き直す"),
        ("タブを閉じて", Act.KEYS, "タブを閉じる"),
        ("前のページに戻って", Act.KEYS, "前のページに戻る"),
        ("ページを更新して", Act.KEYS, "再読み込み"),
        ("もっと下にスクロールして", Act.KEYS, "下にスクロール"),
        ("一番上に戻って", Act.KEYS, "一番上に移動"),
        ("文字を大きくして", Act.KEYS, "表示を拡大"),
        ("全画面にして", Act.KEYS, "全画面表示"),
        ("音楽を止めて", Act.PAUSE, ""),
        ("一時停止", Act.PAUSE, ""),
        ("続きを再生して", Act.PLAY, ""),
        ("次の曲にして", Act.NEXT, ""),
        ("この曲飛ばして", Act.NEXT, ""),
        ("前の曲に戻して", Act.PREVIOUS, ""),
        ("今流れてる曲は何？", Act.WHAT_PLAYS, ""),
        ("画面をロックして", Act.LOCK, ""),
        ("画面を消して", Act.SCREEN_OFF, ""),
        ("スクショ撮って", Act.SCREENSHOT, ""),
        ("ダークモードにして", Act.DARK, ""),
        ("ダークモードをやめて", Act.LIGHT, ""),
        ("パソコンをスリープにして", Act.SLEEP, ""),
        ("シャットダウンして", Act.SHUT_DOWN, ""),
        ("パソコンの電源を切って", Act.SHUT_DOWN, ""),
        ("再起動して", Act.RESTART, ""),
        ("シャットダウンをやめて", Act.STAY_ON, ""),
        ("ごみ箱を空にして", Act.EMPTY_BIN, ""),
        ("CPUの使用率は？", Act.STATE, "cpu"),
        ("GPUの温度教えて", Act.STATE, "gpu"),
        ("メモリどれくらい使ってる？", Act.STATE, "memory"),
        ("空き容量はどれくらい？", Act.STATE, "disk"),
        ("パソコンの調子はどう？", Act.STATE, "all"),
        ("バッテリーの残量は？", Act.STATE, "battery"),
        ("ネットにつながってる？", Act.STATE, "network"),
        ("IPアドレスを教えて", Act.STATE, "address"),
        ("何が重いの？", Act.BUSY, "cpu"),
        ("一番メモリを使ってるアプリは？", Act.BUSY, "memory"),
    ],
)
def test_what_is_understood_at_once(said: str, act: Act, what: str) -> None:
    order = read(said)
    assert order and (order.act, order.what) == (act, what)


@pytest.mark.parametrize(
    ("said", "order"),
    [
        ("音量を上げて", Order(Act.LOUDER, "", 10)),
        ("音量をちょっと下げて", Order(Act.LOUDER, "", -5)),
        ("もっと音を大きくして", Order(Act.LOUDER, "", 15)),
        ("ディスコードの音量をぐっと下げて", Order(Act.LOUDER, "ディスコード", -20)),
        ("音量を３０にして", Order(Act.LEVEL, "", 30)),
        ("音量を250%にして", Order(Act.LEVEL, "", 100)),
        ("音量を半分にして", Order(Act.LEVEL, "", 50)),
        ("音量最大にして", Order(Act.LEVEL, "", 100)),
        ("音量はいくつ？", Order(Act.HOW_LOUD)),
        ("ミュートして", Order(Act.MUTE)),
        ("スポティファイの音を消して", Order(Act.MUTE, "スポティファイ")),
        ("ミュートを解除して", Order(Act.UNMUTE)),
        ("Dドライブの空きは？", Order(Act.STATE, "disk", which="dドライブの空き")),
    ],
)
def test_how_much_and_of_what(said: str, order: Order) -> None:
    assert read(said) == order


@pytest.mark.parametrize(
    "said",
    [
        "調子はどう？",
        "メモリって何？",
        "CPUって何？",
        "今日の天気は？",
        "パソコンについて教えて",
        "ネットワークの勉強方法を教えて",
        "パソコンが重い",
        "レポートを書いて",
        "パソコンの電源を切るとどうなる？",
        "メモ帳を開いてから今日の予定を書いて保存してください、それと明日の分も同じように作っておいてくれると助かります。",
        "",
        "？",
    ],
)
def test_the_rest_is_left_to_the_expert(said: str) -> None:
    assert read(said) is None


@pytest.mark.parametrize(
    ("said", "words", "site"),
    [
        ("ユーチューブで猫の動画を検索して", "猫の動画", "YouTube"),
        ("Googleで python 3.13 の新機能を調べて", "python 3.13 の新機能", "Google"),
        ("「東京 天気」をグーグルで検索して", "東京 天気", "Google"),
        ("アマゾンでUSBケーブルを探して。", "USBケーブル", "Amazon"),
        ("ブラウザで近くのラーメン屋を検索して", "近くのラーメン屋", "Google"),
    ],
)
def test_what_to_look_for_and_where(said: str, words: str, site: str) -> None:
    found = searched(said)
    assert found and found[0] == words
    where = sites.to_look_in(found[1])
    assert where and where.name == site


@pytest.mark.parametrize("said", ["ネットで調べて", "図書館で本を探して", "今日のニュースを調べて"])
def test_not_every_place_is_a_web_site(said: str) -> None:
    found = searched(said)
    assert found is None or sites.to_look_in(found[1]) is None


def test_every_name_of_a_key_is_said_by_some_words() -> None:
    from jarvis.pc.words import _ORDERS

    said = " ".join(pattern for act, pattern in _ORDERS if act is Act.KEYS)
    assert all(f"(?P<{name}>" in said for name in KEYS)


def test_the_words_for_a_search_are_safe_in_an_address() -> None:
    site = sites.find("ユーチューブ")
    assert site
    address = sites.looking_for(site, "猫 & 犬?#")
    assert address == "https://www.youtube.com/results?search_query=%E7%8C%AB%20%26%20%E7%8A%AC%3F%23"
