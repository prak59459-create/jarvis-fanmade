import pytest

from jarvis.core.name import NAME, is_called, last_call, request


@pytest.mark.parametrize(
    ("heard", "asked"),
    [
        ("ジャービス今何時", "今何時"),
        ("ねえ、ジャービス、今日の天気を教えて", "今日の天気を教えて"),
        ("ジャービス", NAME),
        ("ヘイジャービス。", NAME),
        ("Hey Jarvis", NAME),
        ("今何時、ジャービス", "今何時"),
        # What the recogniser makes of it when it is mumbled or far away.
        ("チャービス明日の予定は", "明日の予定は"),
        ("ジャーリス", NAME),
        ("ジャービシュ", NAME),
        ("ヘイジャーリス", NAME),
        ("サービス", NAME),
        ("ジャービスもう寝るね", "もう寝るね"),
        # And of 「ねえ」 and 「ヘイ」 in front of it.
        ("メジャービス", NAME),
        ("レイジャービス。", NAME),
        ("ケイジャービス", NAME),
        ("へえジャービス", NAME),
        ("ニュージャービス今何時", "今何時"),
        ("はい、ジャービス", "はい"),
        ("ねえねえジャービスジャービス", NAME),
        ("ジャービス卿の天気を教えて", "今日の天気を教えて"),
        ("ジャービスきょうは何曜日", "今日は何曜日"),
        ("ジャービス京都の天気を教えて", "京都の天気を教えて"),
    ],
)
def test_calls(heard: str, asked: str) -> None:
    assert request(heard) == asked


@pytest.mark.parametrize(
    "heard",
    [
        "",
        "今日は寒いね",
        "ジャービスの声が好き",
        "ジャービスに聞いてみよう",
        "ジャービスって何",
        "サービスが悪い",
        "このサービス",
        "医療のスペシャリスト",
        "ジャージです",
        "キャビネットです",
        "ジャスミン",
        "ザリガニ",
        "シャリストル",
    ],
)
def test_no_calls(heard: str) -> None:
    assert request(heard) is None


@pytest.mark.parametrize(
    "heard",
    [
        # 「メジャーデビュー」 on television
        "バイトをしながらメジャービス",
        "去年メジャービスした歌手を教えて",
        "新しいマネージャービス",
        "ゼネラルマネージャービスから電話",
        "マネージャービスから電話",
    ],
)
def test_what_may_be_another_word(heard: str) -> None:
    assert request(heard) is not None
    assert request(heard, certain=True) is None


@pytest.mark.parametrize(
    ("heard", "asked"),
    [
        # That is how 「ねえ、ジャービス」 is written.
        ("メジャービス", NAME),
        ("メジャービス今何時", "今何時"),
        ("次のニュースですジャービス", "次のニュースです"),
        ("次のニュースですヘイジャービス", "次のニュースです"),
        ("ライトをオフジャービス", "ライトをオフ"),
        ("おすすめのアニメジャービス", "おすすめのアニメ"),
        ("ねえねえジャービスジャービス", NAME),
        ("ジャービス去年メジャービスした歌手を教えて", "去年メジャービスした歌手を教えて"),
        ("バイトをしながらメジャービスジャービス今何時", "今何時"),
    ],
)
def test_what_is_no_other_word(heard: str, asked: str) -> None:
    assert request(heard, certain=True) == asked


def test_another_word_of_which_the_beginning_is_missing() -> None:
    for heard in "メジャービスしましたが", "ネージャービスから", "ジャービスしましたが":
        assert last_call(heard) == (heard.index("ス") + 1, False)
        assert last_call(heard, cut=True) == (heard.index("ス") + 1, True)
    assert last_call("ですジャービス", cut=True) == (7, False)
    assert last_call("ジャービスしましたがジャービス", cut=True) == (15, False)


def test_where_the_call_ends() -> None:
    talk = "それでは次のニュースですジャービス今何時"
    call = last_call(talk)
    assert call
    assert talk[call.end :] == "今何時"
    assert last_call("ジャービスの声") is None


def test_the_name_comes_up() -> None:
    assert is_called("ねえ、ジャービス。")
    assert not is_called("えーっと")
