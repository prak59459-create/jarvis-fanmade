"""What somebody says whom JARVIS has called."""

import pytest

from jarvis.core.calls import Reaction, Tone
from jarvis.routines.answers import hears

STOP = Reaction()


def hear(tone: Tone, said: str) -> Reaction | None:
    return hears(tone, "7時です。")(said)


@pytest.mark.parametrize(
    "said",
    [
        "止めて",
        "はい",
        "わかった",
        "分かったよ",
        "アラーム止めて",
        "アラームを消して",
        "音を止めて",
        "うるさい",
        "もういい",
        "もう大丈夫",
        "オッケー",
        "OK",
        "了解です",
    ],
)
@pytest.mark.parametrize("tone", Tone)
def test_to_stop_it(tone: Tone, said: str) -> None:
    assert hear(tone, said) == STOP


@pytest.mark.parametrize(
    ("tone", "said", "seconds"),
    [
        (Tone.ALARM, "あと5分", 300),
        (Tone.ALARM, "あと五分だけ", 300),
        (Tone.ALARM, "ごめん、あと10分寝かせて", 600),
        (Tone.ALARM, "10分後にまた起こして", 600),
        (Tone.ALARM, "1時間後に起こして", 3600),
        (Tone.ALARM, "もう少し", 300),
        (Tone.ALARM, "もうちょっと寝かせて", 300),
        (Tone.ALARM, "スヌーズ", 300),
        (Tone.ALARM, "まだ眠い", 300),
        (Tone.ALARM, "二度寝する", 300),
        (Tone.ALARM, "100時間後に起こして", 86400),
        (Tone.TIMER, "あと3分", 180),
        (Tone.TIMER, "3分延長して", 180),
        (Tone.TIMER, "もう少し", 60),
        (Tone.NOTE, "あとで", 600),
        (Tone.NOTE, "後でまた教えて", 600),
        (Tone.NOTE, "今は無理", 600),
        (Tone.NOTE, "30分後に", 1800),
        (Tone.NOTE, "30分後にもう一度教えて", 1800),
    ],
)
def test_to_hear_of_it_again(tone: Tone, said: str, seconds: float) -> None:
    reaction = hear(tone, said)
    assert reaction and reaction.later == seconds
    assert reaction.said.endswith("お知らせします。" if tone is Tone.NOTE else "鳴らします。")


@pytest.mark.parametrize(
    ("tone", "said", "answer"),
    [
        (Tone.ALARM, "起きた", "おはようございます。"),
        (Tone.ALARM, "もう起きてるよ", "おはようございます。"),
        (Tone.ALARM, "もう一度言って", "7時です。"),
        (Tone.NOTE, "もう一回言って", "7時です。"),
        (Tone.TIMER, "ありがとう", "どういたしまして。"),
    ],
)
def test_what_is_answered(tone: Tone, said: str, answer: str) -> None:
    assert hear(tone, said) == Reaction(answer)


@pytest.mark.parametrize("said", ["飲んだ", "もう飲んだよ", "飲みました", "やっておいた", "やった"])
def test_it_is_done_already(said: str) -> None:
    assert hear(Tone.NOTE, said) == STOP
    # That tells nothing about an alarm.
    assert hear(Tone.ALARM, said) is None


@pytest.mark.parametrize("said", ["うん", "んー", "うーん", "ああ", "あー", ""])
def test_who_is_half_asleep_sleeps_on(said: str) -> None:
    reaction = hear(Tone.ALARM, said)
    assert reaction and reaction.goes_on


@pytest.mark.parametrize(
    "said",
    [
        "おはよう",
        "今日の天気は？",
        "電気を消して",
        "8時に起こして",
        "3分のタイマーをかけて",
        "今日は寒いね",
        "明日は休みだった",
    ],
)
@pytest.mark.parametrize("tone", Tone)
def test_something_else(tone: Tone, said: str) -> None:
    assert hear(tone, said) is None
