import pytest

from jarvis.core.name import NAME, called_until, is_called, is_doubtful, request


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


def test_what_may_be_another_word() -> None:
    # 「メジャーデビュー」 on television
    assert is_doubtful("バイトをしながらメジャービス")
    assert is_doubtful("新しいマネージャービス")
    # 「ねえ、ジャービス」 is written like that too.
    assert not is_doubtful("メジャービス")
    assert not is_doubtful("メジャービス今何時")
    assert not is_doubtful("次のニュースですジャービス")
    assert not is_doubtful("次のニュースですヘイジャービス")
    assert not is_doubtful("バイトをしながらメジャービス、ジャービス今何時")
    assert not is_doubtful("今日は寒いね")


def test_where_the_call_ends() -> None:
    talk = "それでは次のニュースですジャービス今何時"
    end = called_until(talk)
    assert end
    assert talk[end:] == "今何時"
    assert called_until("ジャービスの声") is None


def test_the_name_comes_up() -> None:
    assert is_called("ねえ、ジャービス。")
    assert not is_called("えーっと")
