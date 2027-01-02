"""What the user says about being spoken to, and what they ask about how things are."""

import re
import time
from datetime import datetime, timedelta

import pytest

from jarvis.core.events import Outcome
from jarvis.core.hands import Deed
from jarvis.core.tasks import Task, TaskStatus
from jarvis.initiative.initiative import ALWAYS
from jarvis.initiative.status import Status
from jarvis.initiative.wishes import Wishes
from jarvis.memory.history import Past

NOW = datetime(2027, 1, 6, 15, 20)


class Initiative:
    next_morning = datetime(2027, 1, 7, 7)

    def __init__(self) -> None:
        # What the user said to the things that they were told
        self.refused: list[tuple[int, bool]] = []
        self.told_just_now: int | None = None
        self.hushed: datetime | None = None

    def refuse(self, number: int, *, never: bool) -> None:
        self.refused.append((number, never))

    def now(self) -> datetime:
        return NOW

    def hush(self, until: datetime | None) -> None:
        self.hushed = until

    async def says_every_morning(self, what: str) -> str:
        return f"朝: {what}"

    def says_at_night(self) -> str:
        return "夜"


class Talk:
    def __init__(self) -> None:
        self.initiative = Initiative()
        self.work: list[Task] = []
        self.past: list[Past] = []
        self.status = Status(lambda: self.work, lambda: self.past, self.report)
        self.part = Wishes(self.initiative, self.status)  # type: ignore[arg-type]

    async def report(self, work: str) -> str:
        return f"特に問題はありません。{work}"

    def deed(self, text: str) -> Deed | None:
        return self.part.grasp(text)

    async def says(self, text: str) -> str:
        deed = self.deed(text)
        assert deed, text
        return (await deed.do()).said

    def works(self, title: str, who: str = "", *, since: float = 40, **so: bool) -> Task:
        task = Task(1, title, lambda: None)
        task.status, task.who, task.created = TaskStatus.RUNNING, who, time.perf_counter() - since
        for name, value in so.items():
            setattr(task, name, value)
        self.work.append(task)
        return task

    def has_done(self, asked: str, answer: str, outcome: Outcome = Outcome.DONE, ago: float = 300) -> None:
        ended = time.time() - ago
        self.past = [Past(1, asked, "search", "Gemini", ended - 20, ended, outcome, answer, ())]


@pytest.fixture
def talk() -> Talk:
    return Talk()


# What goes on


@pytest.mark.parametrize(
    "text",
    ["今何してる？", "何してるの？", "今は何をしていますか", "今何を調べてるの", "今の作業は？", "作業状況を教えて", "タスク一覧", "今何か動いてる？"],
)  # fmt: skip
async def test_what_goes_on(talk: Talk, text: str) -> None:
    assert await talk.says(text) == "今は手が空いています。ご用件をどうぞ。"
    talk.works("量子コンピューターを調べて", "Gemini", searching=True)
    assert await talk.says(text) == (
        "「量子コンピューターを調べて」を、ジェミニが調べています。始めてから40秒です。"
    )


async def test_several_things_at_once(talk: Talk) -> None:
    talk.works("挨拶文を書いて", "gemma4:12b", since=120)
    talk.works("カーテンを閉める", acting=True, since=2)
    talk.works("東京の人口を調べて", "Groq、gemma4:12b", since=10).status = TaskStatus.QUEUED
    talk.works("もう一つ")
    assert await talk.says("今何してる？") == (
        "「挨拶文を書いて」を、考えています。始めてから2分です。"
        "「カーテンを閉める」を、実行しています。始めてから2秒です。"
        "「東京の人口を調べて」は、順番を待っています。ほかに1件あります。"
    )


# What has become of something


@pytest.mark.parametrize(
    "text",
    ["さっき頼んだのどうなった？", "さっきの件どうなった？", "頼んだやつ終わった？", "調べ物は終わった？", "さっきの調査の結果は？", "進み具合は？", "進捗どう？"],
)  # fmt: skip
async def test_what_has_become_of_it(talk: Talk, text: str) -> None:
    # Then somebody else has to make sense of it.
    assert not talk.deed(text)
    talk.has_done("富士山の高さを調べて", "**3776メートル**です。\n```\n3776\n```\n日本で一番高い山です。")
    assert await talk.says(text) == (
        "「富士山の高さを調べて」は、5分前に終わりました。3776メートルです。日本で一番高い山です。"
    )
    talk.works("東京の人口を調べて", "Groq", searching=True)
    assert await talk.says(text) == (
        "「東京の人口を調べて」を、グロックがまだ調べています。始めてから40秒です。"
    )


async def test_what_came_to_nothing(talk: Talk) -> None:
    talk.has_done("富士山の高さを調べて", "", Outcome.FAILED)
    assert "うまくいきませんでした" in await talk.says("さっきの件どうなった？")
    talk.has_done("富士山の高さを調べて", "", Outcome.STOPPED)
    assert "途中で止めました" in await talk.says("さっきの件どうなった？")
    talk.has_done("富士山の高さを調べて", "3776メートルです。", ago=24 * 3600)
    assert not talk.deed("さっきの件どうなった？")


async def test_whoever_waits_is_impatient(talk: Talk) -> None:
    for text in ("まだ？", "まだ終わらない？", "まだかかる？", "あとどれくらい？", "結果は？"):
        assert not talk.deed(text)
    talk.works("東京の人口を調べて")
    for text in ("まだ？", "まだ終わらない？", "まだかかる？", "あとどれくらい？", "結果は？"):
        assert "まだ考えています" in await talk.says(text)


# How everything is


@pytest.mark.parametrize(
    "text",
    ["状況報告", "状況を報告して", "状況は？", "今の状況を教えて", "何か変わったことある？", "何か気になることはある？", "問題ない？", "異常なし？", "何か報告ある？"],
)  # fmt: skip
async def test_how_everything_is(talk: Talk, text: str) -> None:
    talk.works("東京の人口を調べて")
    deed = talk.deed(text)
    assert deed and deed.looks and deed.outside
    assert (await deed.do()).said.startswith("特に問題はありません。「東京の人口を調べて」を、考えています。")


# To be left in peace


@pytest.mark.parametrize(
    ("text", "until", "said"),
    [
        ("話しかけないで", NOW + timedelta(hours=2), "2時間は"),
        ("今は集中したいから話しかけないで", NOW + timedelta(hours=2), "2時間は"),
        ("しばらく邪魔しないでね", NOW + timedelta(hours=2), "2時間は"),
        ("1時間話しかけないで", NOW + timedelta(hours=1), "1時間は"),
        ("30分だけ、話しかけないで", NOW + timedelta(minutes=30), "30分は"),
        ("今日は話しかけないで", datetime(2027, 1, 7, 7), "明日の7時まで"),
        ("明日まで声をかけないで", datetime(2027, 1, 7, 7), "明日の7時まで"),
        ("自分から話しかけないで", ALWAYS, "これからは"),
        ("もう話しかけないで", ALWAYS, "これからは"),
        ("提案はしなくていいよ", ALWAYS, "これからは"),
    ],
)
async def test_to_be_left_in_peace(talk: Talk, text: str, until: datetime, said: str) -> None:
    answer = await talk.says(text)
    assert talk.initiative.hushed == until
    assert answer.startswith(f"わかりました。{said}、こちらからは話しかけません。")
    assert ("元に戻ります" in answer) is (until == ALWAYS)


async def test_and_to_be_spoken_to_again(talk: Talk) -> None:
    for text in ("話しかけていいよ", "もう話しかけても大丈夫", "また話しかけて", "自分から提案してください"):
        talk.initiative.hushed = ALWAYS
        assert await talk.says(text) == "はい。気づいたことがあれば、お伝えします。"
        assert talk.initiative.hushed is None
    # 「元に戻して」
    deed = talk.deed("話しかけないで")
    assert deed
    done = await deed.do()
    assert done.undo
    await done.undo.do()
    assert talk.initiative.hushed is None


@pytest.mark.parametrize(
    "text",
    ["もう言わないで", "それはもう言わなくていい", "その話はもういいよ", "そういうのはいらない", "もう教えなくていいよ", "提案しないで"],
)  # fmt: skip
async def test_not_to_hear_of_something_again(talk: Talk, text: str) -> None:
    talk.initiative.told_just_now = 5
    deed = talk.deed(text)
    assert deed
    done = await deed.do()
    assert done.said == "わかりました。これについては、もう言いません。"
    assert done.undo
    await done.undo.do()
    assert talk.initiative.refused == [(5, True), (5, False)]


@pytest.mark.parametrize("text", ["もう言わないで", "それはいらない", "その話はもういいよ"])
def test_nothing_was_told(talk: Talk, text: str) -> None:
    assert not talk.deed(text)


@pytest.mark.parametrize(
    "text",
    [
        *("何が好き？", "何したらいい？", "今日は何をする？", "仕事を教えて", "仕事は何？", "状況を説明する文章を書いて", "家の状況は？"),
        *("太郎に話しかけて", "問題を出して", "この問題は簡単？", "何か面白い話ある？", "何かいいことあった？", "話をまとめて"),
        *("作業用の音楽を流して", "彼に言わないで", "さっきの話の続き", "さっきの質問だけど", "静かな曲をかけて", "もういい"),
    ],
)  # fmt: skip
def test_what_means_something_else(talk: Talk, text: str) -> None:
    talk.initiative.told_just_now = 5
    talk.works("東京の人口を調べて")
    talk.has_done("富士山の高さを調べて", "3776メートルです。")
    assert not talk.deed(re.sub(r"\s", "", text))


# What the greetings are for


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("毎朝起きたら今日の天気を教えて", "朝: 今日の天気"),
        ("朝起きたら、天気と予定を教えてほしい", "朝: 天気と予定"),
        ("毎朝起きたら今日の天気を教えてくれるようにして", "朝: 今日の天気"),
        ("毎朝、おはようって言ったら、今日の予定を読み上げて", "朝: 今日の予定"),
        ("朝起きたときにその日の天気を教えて", "朝: その日の天気"),
        ("目が覚めたら今日の予定と天気を言って", "朝: 今日の予定と天気"),
        ("寝る前に戸締まりを確認して", "夜"),
        ("毎晩寝る前に家の戸締りをチェックするようにして", "夜"),
        ("おやすみって言ったら、窓が開いてないか教えて", "夜"),
    ],
)
async def test_what_the_greetings_tell_anyway(talk: Talk, text: str, said: str) -> None:
    assert await talk.says(text) == said


@pytest.mark.parametrize(
    "text",
    ["毎朝起きたらコーヒーメーカーをつけて", "朝起きたら腰が痛い", "寝る前に明日の予定を教えて", "寝る前に電気を消して", "毎朝7時に天気を教えて"],
)  # fmt: skip
def test_what_they_do_not_tell(talk: Talk, text: str) -> None:
    assert talk.deed(text) is None
