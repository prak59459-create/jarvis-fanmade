import pytest

from jarvis.core.claims import Doubt, is_claim, is_past, wants_a_deed


@pytest.mark.parametrize(
    "said",
    [
        "リビングのスタンドライトを点けます。",
        "リビングのエアコンの設定温度を24度に上げました。",
        "まずはリビングのカーテンを閉めますね。",
        "エアコンを26度の冷房に設定しました",
        "すぐに実行いたします。",
        "ファイルを「資料」フォルダに移しておきました。",
        "Chrome を起動しました！",
        "今、確認します。",
    ],
)
def test_what_says_that_something_is_done(said: str) -> None:
    assert is_claim(said)


@pytest.mark.parametrize(
    "said",
    [
        "承知いたしました。",
        "はい、承知しました。",
        "お待たせしました。",
        "リビングの照明は、もうついています。",
        "寝室のほうが暑いと思います。",
        "どの部屋の照明を点けますか？",
        "照明を点けましょうか。",
        "お風呂を沸かす機能はありません。",
        "それは、まだできません。",
        "カーテンを閉めると、部屋が暖かくなります。",
        "加湿器を使うことをお勧めします。",
        "",
    ],
)
def test_what_only_sounds_like_it(said: str) -> None:
    assert not is_claim(said)


def test_who_has_looked_may_say_so() -> None:
    for said in ("会議のメモを確認しました。", "原因を調べてみました。", "ファイルを2つ見つけました。"):
        assert is_claim(said) and not is_claim(said, looked=True)
    assert is_claim("エアコンをつけました。", looked=True)


def test_who_only_wants_to_know_gets_an_answer_but_no_promise() -> None:
    # Nothing was to be done, so this is what somebody else has done.
    assert not is_claim("はい、さっき消しました。", deeds=False)
    # And then nothing would come of it.
    assert is_claim("会議のメモがどのファイルにあるかを確認します。", deeds=False)
    assert not is_claim("会議のメモを確認しました。", deeds=False, looked=True)


def test_what_was_and_what_will_be() -> None:
    assert is_past("カーテンを閉めました。") and not is_past("カーテンを閉めますね。")


@pytest.mark.parametrize(
    ("wish", "deed"),
    [
        ("ちょっと暗いんだけど", True),
        ("部屋が寒いから暖かくして", True),
        ("カーテンを半分だけ開けて、エアコンを26度の冷房にしてくれる？", True),
        ("何か音楽をかけて", True),
        ("リビングと寝室、どっちが暑い？", False),
        ("さっき電気消した？", False),
        ("エアコンは今何度", False),
        ("窓は開いてますか", False),
        ("会議のメモを読んで、決まったことを教えて", False),
        ("報告書の内容をまとめて教えてくれる？", False),
        ("今見てるページを要約して", False),
        ("ダウンロードを見て、いらないものを消して", True),
        ("メモを読んで、それを表にして", True),
        ("写真を探して開いて", True),
        # It takes something to be set, or nothing will be told.
        ("30分後に教えて", True),
        ("毎朝7時に天気を教えて", True),
        ("荷物が届いたら教えて", True),
    ],
)
def test_who_wants_something_done(wish: str, deed: bool) -> None:
    assert wants_a_deed(wish) is deed


def test_an_answer_comes_through_up_to_the_first_claim() -> None:
    doubt = Doubt()
    pieces = [
        "少し",
        "暗いですね。スタンド",
        "ライトを点けます",
        "。ほかも必要ですか？",
        "カーテンは開けました。",
    ]
    assert [doubt.through(piece) for piece in pieces] == ["", "少し暗いですね。", "", "", ""]
    assert doubt.claims and doubt.rest() == ""
    assert doubt.announced() == "スタンドライトを点けます。ほかも必要ですか？"
    sure = Doubt()
    assert sure.through("もうついて") == "" and sure.rest() == "もうついて" and not sure.claims
