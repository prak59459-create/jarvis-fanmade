"""What the deeds are called, in the other forms in which JARVIS says it."""

import pytest

from jarvis import verbs


@pytest.mark.parametrize(
    ("plain", "polite", "please"),
    [
        ("電気を消す", "電気を消します", "電気を消して"),
        ("エアコンをつける", "エアコンをつけます", "エアコンをつけて"),
        ("カーテンを閉じる", "カーテンを閉じます", "カーテンを閉じて"),
        ("照明を50%にする", "照明を50%にします", "照明を50%にして"),
        ("メモ帳を開く", "メモ帳を開きます", "メモ帳を開いて"),
        ("前のページに戻る", "前のページに戻ります", "前のページに戻って"),
        ("ごみ箱に入れる", "ごみ箱に入れます", "ごみ箱に入れて"),
        ("音量を下げる", "音量を下げます", "音量を下げて"),
        ("フォルダーを作る", "フォルダーを作ります", "フォルダーを作って"),
        ("画面を撮る", "画面を撮ります", "画面を撮って"),
        ("電源を切る", "電源を切ります", "電源を切って"),
        ("お風呂に入る", "お風呂に入ります", "お風呂に入って"),
        ("予定を見る", "予定を見ます", "予定を見て"),
        ("荷物が届く", "荷物が届きます", "荷物が届いて"),
        ("人が来る", "人が来ます", "人が来て"),
        ("買い物に行く", "買い物に行きます", "買い物に行って"),
        ("薬を飲む", "薬を飲みます", "薬を飲んで"),
        ("「宿題」と呼ぶ", "「宿題」と呼びます", "「宿題」と呼んで"),
        ("前に出す", "前に出します", "前に出して"),
        ("友達と会う", "友達と会います", "友達と会って"),
        ("会議", "会議", "会議"),
    ],
)
def test_forms(plain: str, polite: str, please: str) -> None:
    assert (verbs.polite(plain), verbs.please(plain)) == (polite, please)


@pytest.mark.parametrize(
    ("polite", "negative", "plain"),
    [
        ("電気を消し", "電気を消さ", "電気を消す"),
        ("電話し", "電話し", "電話する"),
        ("掃除をし", "掃除をし", "掃除をする"),
        ("コピーし", "コピーし", "コピーする"),
        ("薬を飲み", "薬を飲ま", "薬を飲む"),
        ("買い物に行き", "買い物に行か", "買い物に行く"),
        ("友達と会い", "友達と会わ", "友達と会う"),
        ("早く起き", "早く起き", "早く起きる"),
        ("ご飯を食べ", "ご飯を食べ", "ご飯を食べる"),
        ("映画を見", "映画を見", "映画を見る"),
        ("また来", "また来", "また来る"),
    ],
)
def test_back_to_the_plain_form(polite: str, negative: str, plain: str) -> None:
    assert (verbs.from_polite(polite), verbs.from_not(negative)) == (plain, plain)


@pytest.mark.parametrize(
    ("text", "is_one"),
    [
        ("薬を飲む", True),
        ("電話する", True),
        ("ご飯を食べる", True),
        ("会議", False),
        ("ゴミ出し", False),
        ("田中さんの誕生日", False),
        ("プール", False),
    ],
)
def test_what_is_a_verb(text: str, is_one: bool) -> None:
    assert verbs.is_verb(text) is is_one


@pytest.mark.parametrize("text", ["休憩しよう", "そろそろ行こう", "薬", "ゴミ出し", "電気を消して"])
def test_what_is_no_verb_in_its_plain_form(text: str) -> None:
    assert not verbs.is_verb(text)
