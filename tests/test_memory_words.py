"""What is understood of what the user wants JARVIS to remember, and to forget."""

from datetime import date

import pytest

from jarvis.memory import letters
from jarvis.memory.words import ABOUT, Act, Order, read

TODAY = date(2026, 12, 31)


@pytest.mark.parametrize(
    ("said", "kept"),
    [
        ("私の誕生日は5月3日だって覚えておいて", "誕生日は5月3日"),
        ("コーヒーはブラックが好きだから覚えておいて", "コーヒーはブラックが好き"),
        ("覚えておいて、車のナンバーは12の34", "車のナンバーは12の34"),
        ("これ覚えておいて。合鍵は靴箱の引き出し", "合鍵は靴箱の引き出し"),
        ("合鍵は靴箱の引き出しにあるのを覚えといて", "合鍵は靴箱の引き出しにある"),
        ("僕は卵アレルギーなんだ、覚えておいて", "卵アレルギー"),
        ("妻の名前は美香っていうんだけど覚えておいてくれる？", "妻の名前は美香"),
        ("燃えるゴミは火曜と金曜と覚えておいて", "燃えるゴミは火曜と金曜"),
        ("モモという猫を飼っていることを覚えておいてください", "モモという猫を飼っている"),
        ("お酒は飲めないって覚えてて", "お酒は飲めない"),
        ("寝るときはエアコンを27度にしてほしいって覚えておいて", "寝るときはエアコンを27度にしてほしい"),
        # By next week it would be another day.
        ("明日の会議は10時からって覚えておいて", "1月1日の会議は10時から"),
        ("来週の火曜日に歯医者があるって覚えておいて", "1月5日に歯医者がある"),
        ("今日薬を飲んだって覚えておいて", "12月31日に薬を飲んだ"),
    ],
)
def test_what_is_to_be_kept(said: str, kept: str) -> None:
    assert read(said, TODAY) == Order(Act.KEEP, kept)


@pytest.mark.parametrize(
    ("said", "order"),
    [
        ("健太って呼んで", Order(Act.NAME, "健太")),
        ("私のことは健太さんと呼んでください", Order(Act.NAME, "健太さん")),
        ("これからは僕をボスと呼んで", Order(Act.NAME, "ボス")),
        ("関西弁で話して", Order(Act.MANNER, "関西弁で話して")),
        ("これからは短く答えて", Order(Act.MANNER, "短く答えて")),
        ("今後は結論だけ言って", Order(Act.MANNER, "結論だけ言って")),
        ("いつも最後にまとめを付けて", Order(Act.MANNER, "最後にまとめを付けて")),
        ("話し方を元に戻して", Order(Act.MANNER)),
        ("普通に話して", Order(Act.MANNER)),
        ("いつもの話し方に戻して", Order(Act.MANNER)),
    ],
)
def test_how_the_user_wants_to_be_talked_to(said: str, order: Order) -> None:
    assert read(said) == order


@pytest.mark.parametrize(
    "said", ["敬語はやめて", "敬語じゃなくていいよ", "もう敬語は使わないで", "敬語なしでいいよ"]
)
def test_who_wants_no_polite_words_is_understood(said: str) -> None:
    order = read(said)
    assert order and order.act is Act.MANNER and "敬語を使わず" in order.text


@pytest.mark.parametrize(
    ("said", "topic"),
    [
        ("何を覚えてる？", ""),
        ("私について何を覚えてる？", ""),
        ("私のこと何を知ってる？", ""),
        ("覚えてることを全部教えて", ""),
        ("記憶を見せて", ""),
        ("コーヒーについて何か覚えてる？", "コーヒー"),
        ("私の誕生日覚えてる？", "誕生日"),
        ("私の誕生日を覚えていますか", "誕生日"),
        ("猫の名前を覚えてる？", "猫の名前"),
    ],
)
def test_what_is_asked_of_the_memory(said: str, topic: str) -> None:
    assert read(said) == Order(Act.TELL, topic)


@pytest.mark.parametrize(
    ("said", "order"),
    [
        ("コーヒーのことは忘れて", Order(Act.DROP, "コーヒー")),
        ("誕生日は忘れて", Order(Act.DROP, "誕生日")),
        ("私の車のナンバーを記憶から消して", Order(Act.DROP, "車のナンバー")),
        ("今のは忘れて", Order(Act.DROP_LAST)),
        ("さっき覚えたことは忘れて", Order(Act.DROP_LAST)),
        ("それ忘れて", Order(Act.DROP_LAST)),
        ("全部忘れて", Order(Act.DROP_ALL)),
        ("私のことは全部忘れて", Order(Act.DROP_ALL)),
        ("記憶を全部消して", Order(Act.DROP_ALL)),
        ("今の話は忘れて", Order(Act.DROP_TALK)),
        ("会話をリセットして", Order(Act.DROP_TALK)),
        ("話題を変えて", Order(Act.DROP_TALK)),
    ],
)
def test_what_is_to_be_forgotten(said: str, order: Order) -> None:
    assert read(said) == order


@pytest.mark.parametrize(
    "said",
    [
        # Somebody has to know what was said before.
        "それ覚えておいて",
        "今の話を覚えておいて",
        "覚えておいて",
        "この前の話覚えてる？",
        # Not about the memory of JARVIS
        "この部屋を書斎と呼んで",
        "タクシーを呼んで",
        "英語で答えて",
        "もっと短く答えて",
        "電気を消すのを忘れて困った",
        "傘を忘れてない？",
        "鍵をかけ忘れてない？",
        "英単語を覚える方法を教えて",
        "これからは毎朝7時に天気を教えて",
    ],
)
def test_what_is_left_to_the_expert(said: str) -> None:
    assert read(said) is None


@pytest.mark.parametrize(
    ("said", "about"),
    [
        ("それ覚えておいて", True),
        ("この前話した店の名前なんだっけ", True),
        ("昨日調べてもらったことをもう一回教えて", True),
        ("敬語はもういいから、もっと気楽にして", True),
        ("英単語を覚える方法を教えて", True),
        ("敬語を使うのはやめよう", True),
        ("この文を敬語に直して、明日行けなくなった", False),
        ("尊敬語と謙譲語の違いは", False),
        ("記憶力を上げるには？", False),
        ("電気を消して", False),
        ("新しい言葉を覚えるのが好き", False),
    ],
)
def test_when_the_expert_gets_the_tools_for_it(said: str, about: bool) -> None:
    assert bool(ABOUT.search(said)) is about


def test_words_are_found_in_a_text_without_spaces() -> None:
    assert letters.share("誕生日", "妻の誕生日は5月3日") == 1.0
    assert letters.share("Python", "pythonの仮想環境") == 1.0
    assert letters.share("りんご", "りんごが好き") == 1.0
    assert letters.share("猫の名前", "犬の散歩") < 0.3
    # What is in every sentence tells nothing.
    assert letters.share("ことについて教えてください", "それについて教えてください") == 0.0
    assert letters.likeness("駅から徒歩5分の部屋を借りている", "駅から徒歩5分") == 1.0
    assert letters.for_search("猫の名前は？") == '"猫の" OR "の名" OR "名前" OR "前は"'
    assert letters.for_search("猫") == '"猫"*' and letters.share("猫", "猫の名前はモモ") == 1.0
