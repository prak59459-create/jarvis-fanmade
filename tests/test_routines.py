"""What the user says about what is to be done later, and what JARVIS makes of it."""

from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from an_evening import NOW, Evening

from jarvis.agenda import Appointment
from jarvis.core.hands import CannotDo, Leave
from jarvis.routines import conditions, talk, view
from jarvis.routines.rules import Kind, Rule, Rules
from jarvis.routines.times import Every, Interval, Once, Sun

ONLY_ONCE = "一度だけです。毎回なら「毎回」と言ってください。"


@pytest.fixture
def evening(home: Path) -> Evening:
    return Evening(home)


@pytest.mark.parametrize(
    ("text", "said", "kind", "about", "seconds"),
    [
        ("3分タイマー", "3分のタイマーを始めました。", Kind.TIMER, "", 180),
        ("タイマーを3分にセットして", "3分のタイマーを始めました。", Kind.TIMER, "", 180),
        ("3分測って", "3分のタイマーを始めました。", Kind.TIMER, "", 180),
        ("十分後に教えて", "10分のタイマーを始めました。", Kind.TIMER, "", 600),
        ("あと10分経ったら教えて", "10分のタイマーを始めました。", Kind.TIMER, "", 600),
        (
            "パスタのタイマーを8分で",
            "「パスタ」のタイマーを、8分で始めました。",
            Kind.TIMER,
            "パスタ",
            480,
        ),
        (
            "ゆで卵のタイマーを10分でお願い",
            "「ゆで卵」のタイマーを、10分で始めました。",
            Kind.TIMER,
            "ゆで卵",
            600,
        ),
        ("カップ麺3分タイマー", "「カップ麺」のタイマーを、3分で始めました。", Kind.TIMER, "カップ麺", 180),
        ("30分後に起こして", "30分後に、アラームを鳴らします。", Kind.ALARM, "", 1800),
        (
            "10分後に薬を飲むように言って",
            "10分後に、「薬を飲む」とお知らせします。",
            Kind.REMINDER,
            "薬を飲む",
            600,
        ),
        (
            "10分後に休憩しようって言って",
            "10分後に、「休憩しよう」とお知らせします。",
            Kind.REMINDER,
            "休憩しよう。",
            600,
        ),
    ],
)
async def test_after_some_time(
    evening: Evening, text: str, said: str, kind: Kind, about: str, seconds: float
) -> None:
    assert await evening.says(text) == said
    rule = evening.rule
    due = NOW + timedelta(seconds=seconds)
    assert (rule.kind, rule.text, rule.due, rule.when) == (kind, about, due, Once(due, seconds))
    assert rule.asked == text


@pytest.mark.parametrize(
    ("text", "said", "kind", "about", "due"),
    [
        ("明日の7時に起こして", "明日の7時に、アラームを鳴らします。", Kind.ALARM, "", (7, 7, 0)),
        (
            "アラームを6時半にセットして",
            "明日の6時30分に、アラームを鳴らします。",
            Kind.ALARM,
            "",
            (7, 6, 30),
        ),
        ("明日のアラームを7時にかけて", "明日の7時に、アラームを鳴らします。", Kind.ALARM, "", (7, 7, 0)),
        (
            "朝練のアラームを明日の6時に",
            "明日の6時に、「朝練」のアラームを鳴らします。",
            Kind.ALARM,
            "朝練",
            (7, 6, 0),
        ),
        (
            "明日の10時にゴミを出すって教えて",
            "明日の10時に、「ゴミを出す」とお知らせします。",
            Kind.REMINDER,
            "ゴミを出す",
            (7, 10, 0),
        ),
        (
            "18時に母に電話することを思い出させて",
            "今日の18時に、「母に電話する」とお知らせします。",
            Kind.REMINDER,
            "母に電話する",
            (6, 18, 0),
        ),
        (
            "薬のリマインダーを21時にかけて",
            "今日の21時に、「薬」とお知らせします。",
            Kind.REMINDER,
            "薬",
            (6, 21, 0),
        ),
        (
            "明日ゴミを出すのを忘れないように教えて",
            "明日の8時に、「ゴミを出す」とお知らせします。",
            Kind.REMINDER,
            "ゴミを出す",
            (7, 8, 0),
        ),
        ("7時の10分前に教えて", "今日の18時50分にお知らせします。", Kind.REMINDER, "", (6, 18, 50)),
        (
            "22時になったら電気を消して",
            "今日の22時に、リビングの電気を消します。",
            Kind.TASK,
            "リビングの電気を消して",
            (6, 22, 0),
        ),
        (
            "明日エアコンをつけて",
            "明日の8時に、リビングのエアコンをつけます。",
            Kind.TASK,
            "リビングのエアコンをつけて",
            (7, 8, 0),
        ),
        (
            "明日の朝9時に予定を読み上げて",
            "明日の9時に、「予定を読み上げて」にお答えします。",
            Kind.TASK,
            "予定を読み上げて",
            (7, 9, 0),
        ),
    ],
)
async def test_at_some_time(
    evening: Evening, text: str, said: str, kind: Kind, about: str, due: tuple[int, int, int]
) -> None:
    assert await evening.says(text) == said
    rule = evening.rule
    at = datetime(2027, 1, *due)
    assert (rule.kind, rule.text, rule.due, rule.when) == (kind, about, at, Once(at))


@pytest.mark.parametrize(
    ("text", "said", "when"),
    [
        (
            "平日の7時にアラームをかけて",
            "平日の7時に、アラームを鳴らします。",
            Every(7, weekdays=frozenset(range(5))),
        ),
        ("毎日21時に薬を飲むように知らせて", "毎日21時に、「薬を飲む」とお知らせします。", Every(21)),
        ("30分ごとに水を飲むように言って", "30分ごとに、「水を飲む」とお知らせします。", Interval(1800)),
        ("毎朝7時に天気を教えて", "毎日7時に、「天気を教えて」にお答えします。", Every(7)),
        ("これからは19時に電気をつけて", "毎日19時に、リビングの電気をつけます。", Every(19)),
        (
            "毎日日の入りに電気をつけて",
            "毎日、日の入りに、リビングの電気をつけます。",
            Sun(False, 35.66, 139.7, daily=True),
        ),
    ],
)
async def test_again_and_again(evening: Evening, text: str, said: str, when: object) -> None:
    assert await evening.says(text) == said
    assert evening.rule.when == when and evening.rule.repeats
    assert evening.rule.due and evening.rule.due > NOW


@pytest.mark.parametrize(
    ("question", "answer", "said"),
    [
        ("タイマーをかけて", "10分", "10分のタイマーを始めました。"),
        ("タイマー", "5分でお願い", "5分のタイマーを始めました。"),
        ("パスタのタイマーかけて", "8分", "「パスタ」のタイマーを、8分で始めました。"),
        ("タイマーお願い", "8時", "今日の20時に、アラームを鳴らします。"),
        ("アラームをかけて", "6時半", "明日の6時30分に、アラームを鳴らします。"),
        ("明日起こして", "7時に", "明日の7時に、アラームを鳴らします。"),
        ("明日の朝起こして", "7時", "明日の7時に、アラームを鳴らします。"),
        ("3日後に起こして", "7時", "土曜日の7時に、アラームを鳴らします。"),
    ],
)
async def test_what_was_left_out_is_asked_for(
    evening: Evening, question: str, answer: str, said: str
) -> None:
    assert await evening.says(question) in (
        "何分のタイマーにしますか。",
        "何時に起こしますか。",
        "何時に鳴らしますか。",
    )
    assert not evening.rules.all
    assert await evening.says(answer) == said
    assert evening.rule.due


async def test_something_else_is_no_answer(evening: Evening) -> None:
    await evening.says("タイマーをかけて")
    assert await evening.says("電気を消して") == "リビングの電気を消しました。"
    assert evening.deed("10分") is None
    await evening.says("タイマーをかけて")
    evening.now += timedelta(minutes=2)
    assert evening.deed("10分") is None


@pytest.mark.parametrize(
    "text",
    [
        "3分で作れる料理を教えて",
        "タイマーって何",
        "タイマーを作るプログラムを書いて",
        "7時に起こしてくれてありがとう",
        "明日の天気を教えて",
        "明日の朝の天気を教えて",
        "明日、傘がいるか教えて",
        "明日の10時にどこに行けばいいか教えて",
        "7時の電車を教えて",
        "3時に会議があるけどどうしよう",
        "1時間後に雨は降る？",
        "7時に起きる",
        "明日の7時に友達が来て",
        "10分後に出かけるね",
        "電気を消して",
        "電気がついていたら消して",
        "太郎が帰ってきたら一緒に映画を見ようと思う",
        "レストランの予約は何時だっけ",
        "通知を見せて",
        "あと何分",
        "体温を測って",
        # Names, and words of their own, in which there is a day or a time
        "二日酔いに効くものを教えて",
        "三日月の写真を見せて",
        "四日市の天気を教えて",
        "15日目の晩ご飯はカレーって教えて",
        "3日おきに水やりを教えて",
        "一日中雨か教えて",
        "15日締めの意味を教えて",
        "1月15日生まれの有名人を教えて",
        "明日香さんの連絡先を教えて",
        "日曜大工のコツを教えて",
        "火曜サスペンス劇場の主題歌を教えて",
        "毎日新聞の社説を教えて",
        "平日ランチのおすすめを教えて",
        "土日料金を教えて",
        "日の出町の天気を教えて",
        "夜明け前のあらすじを教えて",
        "明日から本気を出すって言って",
    ],
)
def test_what_is_not_for_later(evening: Evening, text: str) -> None:
    assert evening.routines.grasp(text) is None


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("日曜にゴミ出しを教えて", "日曜日の8時に、「ゴミ出し」とお知らせします。"),
        ("日曜ゴミ出しって教えて", "日曜日の8時に、「ゴミ出し」とお知らせします。"),
        ("土曜の朝ゴミ出しを教えて", "土曜日の7時に、「ゴミ出し」とお知らせします。"),
        ("明日ゴミ出し教えて", "明日の8時に、「ゴミ出し」とお知らせします。"),
        ("毎朝天気を教えて", "毎日7時に、「天気を教えて」にお答えします。"),
        ("毎朝、ニュースを教えて", "毎日7時に、「ニュースを教えて」にお答えします。"),
        ("15日リマインドして", "1月15日金曜日の8時にお知らせします。"),
        ("7時に薬を教えて", "今日の19時に、「薬」とお知らせします。"),
        # Not a word of which one could be reminded, but a question
        ("明日の7時に英単語の意味を教えて", "明日の7時に、「英単語の意味を教えて」にお答えします。"),
    ],
)
async def test_a_day_without_an_hour(evening: Evening, text: str, said: str) -> None:
    assert await evening.says(text) == said


@pytest.mark.parametrize(
    ("text", "first", "then", "said"),
    [
        (
            "30分だけ電気をつけて",
            "light.turn_on",
            "リビングの電気を消して",
            "リビングの電気をつけました。30分後に、リビングの電気を消します。",
        ),
        (
            "30分だけ暖房をつけて",
            "climate.",
            "リビングのエアコンを消して",
            "リビングのエアコンを暖房でつけました。30分後に、リビングのエアコンを消します。",
        ),
        (
            "22時までテレビをつけておいて",
            "",
            "リビングのテレビを消して",
            "リビングのテレビは、もうついています。今日の22時に、リビングのテレビを消します。",
        ),
        (
            "5分間テレビをミュートして",
            "media_player.volume_mute",
            "リビングのテレビのミュートを解除して",
            "リビングのテレビを消音にしました。5分後に、リビングのテレビの消音をやめます。",
        ),
    ],
)
async def test_for_a_while(evening: Evening, text: str, first: str, then: str, said: str) -> None:
    assert await evening.says(text) == said
    assert evening.rule.text == then
    assert "".join(evening.link.told[:1]).startswith(first)


async def test_a_door_is_open_for_a_while(evening: Evening) -> None:
    assert await evening.says("30分だけ玄関の鍵を開けて") == (
        "? 玄関の鍵を開けてもよろしいですか。30分後に、玄関の鍵をかけます。"
    )


@pytest.mark.parametrize("text", ["1時間だけエアコンを24度にして", "30分だけ玄関の鍵はどうなってる"])
def test_what_does_not_end_by_itself(evening: Evening, text: str) -> None:
    assert evening.routines.grasp(text) is None


async def test_when_something_happens(evening: Evening) -> None:
    assert await evening.says("玄関のドアが閉まったら5分後に電気を消して") == (
        "玄関のドアが閉まったら、5分後に、リビングの電気を消します。一度だけです。毎回なら「毎回」と言ってください。"
        "今はもうそうなっているので、次からです。"
    )
    rule = evening.rule
    assert isinstance(rule.when, conditions.Becomes) and rule.after == 300 and not rule.always
    assert rule.due is None and rule.deed == "リビングの電気を消す"
    assert await evening.says("毎回") == "はい、毎回そうします。"
    assert evening.rule.always
    assert evening.deed("毎回") is None


async def test_every_time_and_only_then(evening: Evening) -> None:
    said = await evening.says("夜中に玄関のドアが開いたら毎回教えて")
    assert said == "22時から5時の間に、玄関のドアが開いたら、お知らせします。"
    assert evening.rule.always and evening.rule.hours == conditions.Hours(22 * 60, 5 * 60)
    assert await evening.says("一度だけでいい") == "はい、一度だけにします。"
    assert not evening.rule.always


async def test_what_is_not_possible_is_told(evening: Evening) -> None:
    evening.here = None
    for text, why in {
        "今日の朝9時に教えて": "もう過ぎています",
        "日の入りに電気をつけて": "天気の場所",
        "明日の7時に書斎のエアコンをつけて": "ありません",
        "会議の10分前に教えて": "カレンダー",
    }.items():
        with pytest.raises(CannotDo, match=why):
            evening.routines.grasp(text)


@pytest.mark.parametrize(
    ("text", "said", "told"),
    [
        ("明日は早いから6時に起こして", "明日の6時に、アラームを鳴らします。", ""),
        ("明日は朝から会議なので、7時に起こしてください", "明日の7時に、アラームを鳴らします。", ""),
        ("今から寝るから、30分後に起こして", "30分後に、アラームを鳴らします。", ""),
        ("カレーを煮込むから20分のタイマーをかけて", "20分のタイマーを始めました。", ""),
        ("お湯を沸かしてるから3分後に教えて", "3分のタイマーを始めました。", ""),
        (
            "電話しないといけないから10分後に教えて",
            "10分後に、「電話する」とお知らせします。",
            "電話する時間です。",
        ),
        (
            "明日の朝、燃えるゴミを出すの忘れそうだから、8時ごろに声かけてくれない？",
            "明日の8時に、「燃えるゴミを出す」とお知らせします。",
            "燃えるゴミを出す時間です。",
        ),
        (
            "薬を飲むのを忘れるから、毎日21時に教えて",
            "毎日21時に、「薬を飲む」とお知らせします。",
            "薬を飲む時間です。",
        ),
        (
            "電気を消し忘れるから23時に言って",
            "今日の23時に、「電気を消す」とお知らせします。",
            "電気を消す時間です。",
        ),
        (
            "傘を忘れがちだから、明日の8時に言って",
            "明日の8時に、「傘を忘れないでください」とお知らせします。",
            "傘を忘れないでください。",
        ),
        (
            "洗濯物を取り込みたいから17時に教えて",
            "今日の17時に、「洗濯物を取り込む」とお知らせします。",
            "洗濯物を取り込む時間です。",
        ),
        ("会議があるから20時に教えて", "今日の20時に、「会議がある」とお知らせします。", "会議があります。"),
        ("20時に会議があるから教えて", "今日の20時に、「会議がある」とお知らせします。", "会議があります。"),
        ("寝るから23時に教えて", "今日の23時にお知らせします。", "23時になりました。"),
        ("23時に寝るから教えて", "今日の23時に、「寝る」とお知らせします。", "寝る時間です。"),
        ("疲れたから17時に教えて", "今日の17時にお知らせします。", "17時になりました。"),
        # When it is, as it is called at that time
        (
            "明日はゴミの日だから7時に教えて",
            "明日の7時に、「ゴミの日です」とお知らせします。",
            "ゴミの日です。",
        ),
        (
            "明日はゴミの日だから今夜21時に教えて",
            "今日の21時に、「明日はゴミの日です」とお知らせします。",
            "明日はゴミの日です。",
        ),
        (
            "明日歯医者に行くから、今日の21時に教えて",
            "今日の21時に、「明日、歯医者に行く予定です」とお知らせします。",
            "明日、歯医者に行く予定です。",
        ),
        (
            "来週の水曜の10時に歯医者があるから、前の日の夜に教えて",
            "火曜日の21時に、「明日の10時に歯医者があります」とお知らせします。",
            "明日の10時に歯医者があります。",
        ),
        (
            "20日が締め切りだから、3日前の朝に教えて",
            "1月17日日曜日の7時に、「水曜日が締め切りです」とお知らせします。",
            "水曜日が締め切りです。",
        ),
        (
            "明日、会議なんだけど、当日の8時に教えて",
            "明日の8時に、「会議です」とお知らせします。",
            "会議です。",
        ),
        # So long before it
        (
            "17時から会議があるから、10分前に教えて",
            "今日の16時50分に、「17時から会議がある」とお知らせします。",
            "17時から会議があります。",
        ),
        (
            "明日の10時の電車に乗るので30分前になったら教えて",
            "明日の9時30分に、「10時の電車に乗る」とお知らせします。",
            "10時の電車に乗る時間です。",
        ),
        (
            "30分後に出かけるから、10分前に教えて",
            "今日の15時40分に、「出かける」とお知らせします。",
            "出かける時間です。",
        ),
        (
            "会議は明日の10時からだから、30分前に教えて",
            "明日の9時30分に、「会議は明日の10時からです」とお知らせします。",
            "会議は明日の10時からです。",
        ),
        (
            "あと30分で出なきゃいけないから、25分後に教えて",
            "25分後に、「出る」とお知らせします。",
            "出る時間です。",
        ),
        (
            "友達の誕生日が25日だから、その日の朝に教えて",
            "1月25日月曜日の7時に、「友達の誕生日が25日です」とお知らせします。",
            "友達の誕生日が25日です。",
        ),
        # Again and again
        ("毎日薬を飲むから21時に教えて", "毎日21時に、「薬を飲む」とお知らせします。", "薬を飲む時間です。"),
        (
            "毎週水曜は燃えないゴミの日だから、水曜の朝7時に教えて",
            "毎週水曜日の7時に、「燃えないゴミの日です」とお知らせします。",
            "燃えないゴミの日です。",
        ),
        ("平日は早いから6時に起こして", "平日の6時に、アラームを鳴らします。", ""),
        ("明日6時に起きなきゃいけないから起こして", "明日の6時に、アラームを鳴らします。", ""),
        ("7時に起きたいから6時50分に起こして", "明日の6時50分に、アラームを鳴らします。", ""),
        (
            "定例会議があるから10分前に教えて",
            "今日の16時50分に、「10分後に、定例会議です」とお知らせします。",
            "10分後に、定例会議です。",
        ),
        # What is done then, and why
        ("寝るから30分後にテレビを消して", "30分後に、リビングのテレビを消します。", ""),
        (
            "友達に会うから、明日の9時に駅までの行き方を教えて",
            "明日の9時に、「友達に会うから、駅までの行き方を教えて」にお答えします。",
            "",
        ),
        ("危ないから、玄関のドアが開いたら教えて", "玄関のドアが開いたら、お知らせします。", ""),
        ("明日から毎日7時に起こして", "毎日7時に、アラームを鳴らします。", ""),
    ],
)
async def test_for_a_reason(evening: Evening, text: str, said: str, told: str) -> None:
    evening.plans.now = (Appointment("定例会議", NOW.replace(hour=17, minute=0), NOW.replace(hour=18)),)
    assert (await evening.says(text)).removesuffix(ONLY_ONCE) == said
    if told:
        assert evening.rule.due
        assert talk.at_its_time(evening.rule, evening.rule.due) == told


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("面接があるから10分前に教えて", "見つかりません"),
        ("飛行機に乗るから前の日の夜に教えて", ""),
        ("来週から毎日7時に起こして", "決められません"),
    ],
)
def test_nobody_knows_when_that_is(evening: Evening, text: str, why: str) -> None:
    evening.plans.now = ()
    if why:
        with pytest.raises(CannotDo, match=why):
            evening.deed(text)
    else:
        assert evening.deed(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "洗濯機が終わったら教えてほしいのと、10分後に加湿器もつけてくれる？",
        "毎朝起きたら今日の天気を教えてくれるようにして",
        "朝が苦手だから、毎朝7時と7時10分に起こして",
        "毎朝7時と7時10分に起こして",
        "8時から毎時間教えて",
        "毎日寝る前に今日の予定をまとめて",
    ],
)
def test_what_is_understood_by_half_is_left_to_the_expert(evening: Evening, text: str) -> None:
    assert evening.deed(text) is None and evening.gateway.concerns(text)


async def test_before_something_that_is_planned(evening: Evening) -> None:
    evening.plans.now = (
        Appointment("定例会議", NOW.replace(hour=17, minute=0), NOW.replace(hour=18)),
        Appointment("歯医者", datetime(2027, 1, 7, 10, 30), datetime(2027, 1, 7, 11)),
    )
    assert await evening.says("会議の10分前に教えて") == (
        "今日の16時50分に、「10分後に、定例会議です」とお知らせします。"
    )
    evening.rules.drop(evening.rule.id)
    assert "今日の16時55分" in await evening.says("次の予定の5分前に教えて")
    evening.rules.drop(evening.rule.id)
    assert "明日の9時30分" in await evening.says("歯医者の1時間前に教えて")
    with pytest.raises(CannotDo, match="見つかりません"):
        evening.deed("面接の1時間前に教えて")


# What takes a yes


async def test_what_takes_a_yes_is_asked_about_when_it_is_set(evening: Evening) -> None:
    evening.allowed["home"] = Leave.ASK
    assert await evening.says("10分後に電気を消して") == (
        "? 10分後に、リビングの電気を消します。よろしいですか。"
    )
    evening.now += timedelta(seconds=30)
    await evening.says("10分後に電気を消して", agreed=True)
    assert evening.rule.agreed and evening.rule.due == NOW + timedelta(minutes=10, seconds=30)


@pytest.mark.parametrize(
    "text", ["明日の8時に玄関の鍵を開けて", "毎日8時に玄関の鍵を開けて", "窓が開いたら玄関の鍵を開けて"]
)
async def test_a_lock_is_asked_about_at_that_time(evening: Evening, text: str) -> None:
    assert "そのときに、してもよいか確認します。" in await evening.says(text)
    assert not evening.rule.agreed


def test_what_is_never_done_is_not_done_later(evening: Evening) -> None:
    evening.allowed["home"] = Leave.REFUSED
    with pytest.raises(CannotDo, match="しない設定"):
        evening.deed("10分後に電気を消して")


# What there is


async def test_how_long_it_takes(evening: Evening) -> None:
    await evening.says("10分のタイマー")
    evening.now += timedelta(minutes=2, seconds=5)
    for text in ("タイマーはあとどれくらい？", "あと何分", "残り時間は", "タイマーの残り時間を教えて"):
        assert await evening.says(text) == "あと7分55秒です。"
    await evening.says("パスタのタイマーを8分で")
    assert await evening.says("あと何分") == (
        "10分のタイマーは、あと7分55秒です。「パスタ」のタイマーは、あと8分です。"
    )
    assert await evening.says("パスタのタイマーはあと何分") == "「パスタ」のタイマーは、あと8分です。"


@pytest.mark.parametrize(
    "text",
    [
        "妹の誕生日は5月3日、覚えておいて",
        "明日の10時に歯医者って覚えといて",
        "毎週金曜は燃えるゴミの日、覚えてね",
    ],
)
def test_what_is_to_be_kept_is_for_the_memory(evening: Evening, text: str) -> None:
    assert evening.routines.grasp(text) is None


async def test_what_there_is(evening: Evening) -> None:
    assert await evening.says("アラームは何時？") == "アラームは、ありません。"
    assert await evening.says("予約を見せて") == "予約は、ありません。"
    assert evening.routines.grasp("レストランの予約を見せて") is None
    await evening.says("平日の7時に起こして")
    assert await evening.says("アラームは何時？") == "平日の7時のアラームがあります。"
    assert await evening.says("明日のアラームは何時") == "平日の7時のアラームがあります。"
    await evening.says("22時に電気を消して")
    assert await evening.says("予約を見せて") == (
        "2件あります。今日の22時にリビングの電気を消す、平日の7時のアラームです。"
    )
    await evening.says("玄関のドアが開いたら教えて")
    await evening.says("毎日21時に薬を飲むように知らせて")
    assert await evening.says("予約の一覧") == (
        "4件あります。毎日21時の「薬を飲む」のお知らせ、今日の22時にリビングの電気を消す、"
        "平日の7時のアラーム、玄関のドアが開いたら、お知らせです。"
    )
    assert await evening.says("薬のリマインダーはいつ") == "毎日21時の「薬を飲む」のお知らせがあります。"


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("タイマーを止めて", 3),
        ("7時のアラームを消して", 3),
        ("アラームはもういらない", 3),
        ("薬のリマインダーを取り消して", 3),
        ("電気を消す予約をキャンセルして", 3),
        ("22時の予約を取り消して", 3),
        ("予約を全部取り消して", 1),
        ("全部の予約を消して", 1),
        ("最後の予約を取り消して", 3),
    ],
)
async def test_what_is_no_longer_wanted(evening: Evening, text: str, left: int) -> None:
    for wish in ("10分のタイマー", "平日の7時に起こして", "22時に電気を消して", "21時に薬を飲むように言って"):
        await evening.says(wish)
        evening.now += timedelta(seconds=1)
    before = evening.rules.all
    assert await evening.says(text) in (
        "10分のタイマーを取り消しました。",
        "平日の7時のアラームを取り消しました。",
        "今日の21時の「薬を飲む」のお知らせを取り消しました。",
        "今日の22時にリビングの電気を消すを取り消しました。",
        "3件を取り消しました。",
    )
    assert len(evening.rules.all) == left
    undo = evening.deed("元に戻して")
    assert undo
    await undo.do()
    assert evening.rules.all == before


async def test_which_one_is_meant(evening: Evening) -> None:
    await evening.says("10分のタイマー")
    await evening.says("パスタのタイマーを8分で")
    question = "2件あります。「パスタ」のタイマー、10分のタイマーです。どれを取り消しますか。"
    assert await evening.says("タイマーを止めて") == question
    assert await evening.says("パスタ") == "「パスタ」のタイマーを取り消しました。"
    await evening.says("3分のタイマー")
    await evening.says("タイマーを止めて")
    assert await evening.says("全部") == "2件を取り消しました。"
    assert await evening.says("タイマーを止めて") == "タイマーは、ありません。"


async def test_an_alarm_has_a_day_off(evening: Evening) -> None:
    await evening.says("平日の7時に起こして")
    assert await evening.says("明日のアラームは鳴らさないで") == (
        "明日の7時のアラームは、お休みにします。次は、明後日の7時です。"
    )
    assert evening.rule.due == datetime(2027, 1, 8, 7)
    assert await evening.says("明後日は休みだから、アラームを止めて") == (
        "明後日の7時のアラームは、お休みにします。次は、月曜日の7時です。"
    )


async def test_another_time(evening: Evening) -> None:
    await evening.says("平日の7時に起こして")
    assert await evening.says("アラームを6時半に変えて") == "平日の6時30分に変えました。"
    assert evening.rule.when == Every(6, 30, frozenset(range(5)))
    assert evening.rule.due == datetime(2027, 1, 7, 6, 30)
    await evening.says("10分のタイマー")
    assert await evening.says("タイマーを3分延ばして") == "あと13分です。"
    assert await evening.says("あと5分追加して") == "あと18分です。"
    assert await evening.says("タイマーを10分短くして") == "あと8分です。"
    with pytest.raises(CannotDo, match="過ぎて"):
        evening.deed("タイマーを10分短くして")
    assert evening.deed("リマインダーを8時に変えて")
    await evening.says("明日の9時に母に電話するって教えて")
    assert await evening.says("明日のリマインダーを10時にして") == "明日の10時に変えました。"


# What is kept


async def test_all_of_it_is_still_there_tomorrow(evening: Evening) -> None:
    for text in (
        "10分のタイマー",
        "平日の7時に起こして",
        "30分ごとに水を飲むように言って",
        "毎日日の入りに電気をつけて",
        "夜中に玄関のドアが開いたら毎回教えて",
        "室温が28度を超えたらエアコンをつけて",
        "洗濯機が止まったら教えて",
        "みんな出かけたら電気を消して",
        "ゲームを始めたら教えて",
        "雨が降ってきたら教えて",
        "パソコンをつけたら天気を教えて",
    ):
        await evening.says(text)
    rules = Rules(evening.store)
    assert rules.all == evening.rules.all and len(rules.all) == 11
    assert rules.all[0].id == 1


def test_what_cannot_be_read_any_more_is_left_out(evening: Evening) -> None:
    evening.rules.add(Rule(Kind.TIMER, Once(NOW, 60)))
    with evening.store as store:
        store.execute("UPDATE rules SET what = '{}'")
    assert Rules(evening.store).all == []


def test_the_screens_hear_of_every_change(evening: Evening) -> None:
    heard: list[int] = []
    rules = Rules(evening.store, lambda: heard.append(1))
    rule = rules.add(Rule(Kind.TIMER, Once(NOW, 60)))
    rules.put(replace(rule, text="パスタ"))
    assert rules.get(rule.id) == replace(rule, text="パスタ")
    assert rules.drop(rule.id) and not rules.drop(rule.id)
    rules.put(rule)
    assert not rules.all and len(heard) == 3


# The tools


async def use(evening: Evening, name: str, /, **filled_in: object) -> str:
    (tool,) = [tool for tool in evening.gateway.tools() if tool.name == name]
    deed = await tool.use(filled_in)
    if isinstance(deed, str):
        return deed
    return (await evening.gateway.perform(deed, wish="", agreed=True)).said


async def test_what_the_screens_show(evening: Evening) -> None:
    for text in (
        *("パスタのタイマーを8分で", "平日の7時に起こして", "明日の9時に歯医者に行くように言って"),
        *("10分後に休憩しようって言って", "玄関のドアが開くたびに教えて", "ドアが開いたら電気をつけて"),
    ):
        await evening.says(text)
    evening.routines.pause(next(rule.id for rule in evening.rules.all if rule.kind is Kind.ALARM), True)
    shown = view.shown(evening.rules.all, NOW)["rules"]
    assert [(rule["kind"], rule["what"], rule["when"], rule["pauses"]) for rule in shown] == [
        ("timer", "パスタ", "", False),
        # It is said as it stands, but in a list a full stop looks odd.
        ("reminder", "休憩しよう", "", False),
        ("reminder", "歯医者に行く", "", False),
        ("alarm", "アラーム", "平日の7時", True),
        ("reminder", "お知らせ", "玄関のドアが開いたら（毎回）", True),
        ("task", "リビングの電気をつける", "玄関のドアが開いたら", True),
    ]
    assert (shown[0]["due"], shown[0]["length"]) == ((NOW + timedelta(minutes=8)).timestamp(), 480)
    assert [rule["active"] for rule in shown] == [True, True, True, False, True, True]
    assert shown[3]["due"] is None and shown[4]["due"] is None and shown[1]["length"] == 0
    assert talk.called(evening.rules.all[1], NOW) == "今日の15時30分の「休憩しよう」のお知らせ"


async def test_the_expert_plans_something(evening: Evening) -> None:
    said = await use(evening, "schedule", when="明日の7時半", kind="do", text="天気を教えて")
    assert said == "明日の7時30分に、「天気を教えて」にお答えします。"
    assert "1: 明日の7時30分に天気を見る" in evening.gateway.surroundings()
    said = await use(
        evening, "schedule", when="玄関のドアが開いたら", kind="tell", text="靴をそろえる", always=True
    )
    assert said.startswith("玄関のドアが開いたら、「靴をそろえる」とお知らせします。")
    assert evening.rules.all[-1].always
    assert "アラームを鳴らします" in await use(evening, "schedule", when="10分後", kind="alarm", text="")
    assert await use(evening, "unschedule", number=1) == "明日の7時30分に天気を見るを取り消しました。"
    assert "ありません" in await use(evening, "unschedule", number=7)
    assert "書いてください" in await use(evening, "schedule", when="", kind="tell", text="何か")
    with pytest.raises(CannotDo, match="分かりません"):
        await use(evening, "schedule", when="そのうち", kind="tell", text="何か")
    with pytest.raises(CannotDo, match=r"食洗機が終わったら.*つながっていない"):
        await use(evening, "schedule", when="食洗機が終わったら", kind="tell", text="終わりました")


@pytest.mark.parametrize(
    ("text", "about"),
    [
        ("タイマーとか使って料理を手伝って", True),
        ("10分後に今日の予定をまとめて", True),
        ("毎朝おすすめの曲を流して", True),
        ("1時間だけエアコンを24度にして", True),
        ("5分だけ話を聞いて", True),
        ("Pythonのリストについて教えて", False),
        ("東京タワーの高さは", False),
    ],
)
def test_what_the_tools_are_for(evening: Evening, text: str, about: bool) -> None:
    assert evening.routines.concerns(text) is about
