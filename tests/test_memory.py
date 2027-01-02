"""What JARVIS keeps in mind for good, and when it makes use of it."""

import asyncio
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import numpy as np
import pytest
from a_memory import Meant, Reader
from conftest import StubServer

from jarvis.core.conversation import Turn
from jarvis.core.events import ErrandOver, Outcome, Source
from jarvis.core.hands import CannotDo, Deed, Leave
from jarvis.core.ollama import OllamaModel, client
from jarvis.gateway.gateway import Gateway
from jarvis.gateway.record import Record
from jarvis.memory import meaning as meanings
from jarvis.memory.history import History
from jarvis.memory.learning import learn
from jarvis.memory.library import FITS, WORTH_READING, Library, Sort, passages
from jarvis.memory.meaning import Meaning
from jarvis.memory.memory import Memory
from jarvis.memory.notes import Kind, Notes
from jarvis.memory.notes import Source as From
from jarvis.store import Store, open_store


@pytest.fixture
def store(home: Path) -> Iterator[Store]:
    store = open_store(home / "data" / "jarvis.db")
    yield store
    store.close()


@pytest.fixture
def meant() -> Meant:
    return Meant()


@pytest.fixture
def library(store: Store, meant: Meant) -> Library:
    return Library(store, meant)


class World:
    """The memory as one of the hands of JARVIS."""

    def __init__(self, store: Store, library: Library, meant: Meant) -> None:
        self.fresh = self.news = 0
        self.memory = Memory(
            store, library, meant, changed=self._changed, start_afresh=lambda: setattr(self, "fresh", 1)
        )
        self.gateway = Gateway(Record(store), dict)
        self.gateway.parts = [self.memory]

    def _changed(self) -> None:
        self.news += 1

    async def say(self, text: str) -> str:
        """What comes of it if the user says yes to everything."""
        deed = self.gateway.grasp(text)
        assert deed, text
        return (await self.gateway.perform(deed, wish=text, agreed=True)).said

    async def write(
        self, text: str, kind: Kind = Kind.FACT, *, shared: bool = False, instead_of: int = 0
    ) -> str:
        """The same for what was written on a screen."""
        deed = self.memory.write_down(text, kind, shared=shared, instead_of=instead_of)
        return (await self.gateway.perform(deed, wish="", agreed=True)).said

    async def use(self, name: str, **filled_in: object) -> str:
        tool = next(tool for tool in self.gateway.tools() if tool.name == name)
        deed = await tool.use(filled_in)
        if isinstance(deed, str):
            return deed
        return (await self.gateway.perform(deed, wish="", agreed=True)).said

    @property
    def texts(self) -> list[str]:
        return [note.text for note in self.memory.notes.all]


@pytest.fixture
def world(store: Store, library: Library, meant: Meant) -> World:
    return World(store, library, meant)


def turn(user: str, reply: str, *, ago: float = 0, source: Source = Source.EXPERT, **more: Any) -> Turn:
    turn = Turn(int(1000 - ago / 10), user, at=datetime.now() - timedelta(seconds=ago), **more)
    turn.finish(reply, source)
    return turn


# What the user wants kept in mind


async def test_what_is_told_stays(world: World, store: Store) -> None:
    assert await world.say("私の誕生日は5月3日って覚えておいて") == "誕生日は5月3日、と覚えました。"
    assert await world.say("コーヒーはブラックが好きだから覚えておいて")
    assert Notes(store).all == world.memory.notes.all
    assert world.texts == ["誕生日は5月3日", "コーヒーはブラックが好き"] and world.news == 2
    assert await world.say("さっきの取り消して") == "元に戻しました。"
    assert world.texts == ["誕生日は5月3日"]


async def test_nobody_reads_in_the_record_what_it_was(world: World) -> None:
    await world.say("私の誕生日は5月3日って覚えておいて")
    ((entry, can_be_undone),) = world.gateway.latest()
    assert entry.what == "覚える" and can_be_undone
    assert "誕生日" not in str(entry)


def test_what_was_left_undone_is_told_once(store: Store) -> None:
    history = History(store)
    assert history.left_undone() == []
    history.note_work(["京都の天気を調べて", "挨拶文を書いて"])
    # JARVIS crashes.
    assert History(store).left_undone() == ["京都の天気を調べて", "挨拶文を書いて"]
    assert History(store).left_undone() == []
    history.note_work(["挨拶文を書いて"])
    history.note_work([])
    assert History(store).left_undone() == []


async def test_a_second_value_is_a_correction(world: World) -> None:
    await world.say("私の誕生日は5月3日って覚えておいて")
    await world.say("妹は大阪に住んでるって覚えておいて")
    assert await world.say("誕生日は5月4日って覚えておいて") == "誕生日は5月4日、に直しました。"
    # Something else about the same person
    await world.say("妹は猫が好きって覚えておいて")
    assert world.texts == ["誕生日は5月4日", "妹は大阪に住んでる", "妹は猫が好き"]
    await world.say("妹は東京に住んでるって覚えておいて")
    assert world.texts == ["誕生日は5月4日", "妹は東京に住んでる", "妹は猫が好き"]
    await world.say("元に戻して")
    assert "妹は大阪に住んでる" in world.texts and "妹は東京に住んでる" not in world.texts


@pytest.mark.parametrize(
    "said",
    [
        "銀行の暗証番号は1234って覚えておいて",
        "パスワードはhunter2だから覚えておいて",
        "カードは4111 1111 1111 1111って覚えておいて",
    ],
)
async def test_secrets_are_not_kept(world: World, said: str) -> None:
    with pytest.raises(CannotDo, match="覚えないことにしています"):
        world.gateway.grasp(said)
    assert not world.texts


async def test_that_a_password_was_changed_is_no_secret(world: World) -> None:
    await world.say("Wi-Fiのパスワードを変えたのは12月って覚えておいて")
    assert world.texts


async def test_there_is_one_name_to_be_called_by(world: World) -> None:
    assert "「健太」とお呼びします" in await world.say("健太って呼んで")
    await world.say("これからはボスって呼んで")
    assert world.texts == ["「ボス」と呼ぶ"] and world.memory.name == "ボス"
    await world.say("元に戻して")
    assert world.memory.name == "健太"
    # Nobody outside gets to know it.
    assert world.memory.hide("健太、できました。") == "持ち主さん、できました。"
    assert not (await world.memory.recollect("やあ", outside=True, documents=True)).manner


async def test_wishes_about_talking_replace_each_other(world: World) -> None:
    await world.say("健太って呼んで")
    await world.say("敬語はやめて")
    await world.say("これからは短く答えて")
    await world.say("これからは敬語で話して")
    assert world.texts == ["「健太」と呼ぶ", "短く答えて", "敬語で話して"]
    known = await world.memory.recollect("やあ", outside=True, documents=False)
    assert known.manner == ("短く答えて", "敬語で話して") and not known.private
    await world.say("話し方を元に戻して")
    assert world.texts == ["「健太」と呼ぶ"]


async def test_what_is_known_is_told(world: World) -> None:
    assert "まだ、何も覚えていません" in await world.say("何を覚えてる？")
    for text in ("コーヒーはブラックが好き", "誕生日は5月3日", "猫の名前はモモ"):
        await world.say(f"{text}って覚えておいて")
    said = await world.say("覚えてることを全部教えて")
    assert said.startswith("覚えているのは、3件です。") and "誕生日は5月3日。" in said
    assert await world.say("コーヒーについて何か覚えてる？") == "「コーヒーはブラックが好き」と覚えています。"
    # Whether it was talked about, only somebody can tell who understands what fits.
    assert world.gateway.grasp("円周率を覚えてる？") is None
    for count in range(6):
        await world.say(f"テスト{count}番の話って覚えておいて")
    assert "画面の「記憶」で" in await world.say("何を覚えてる？")


async def test_what_was_named_last_is_forgotten_with_a_word(world: World) -> None:
    with pytest.raises(CannotDo, match="最近覚えたことはありません"):
        world.gateway.grasp("今のは忘れて")
    await world.say("コーヒーはブラックが好きって覚えておいて")
    await world.say("猫の名前はモモって覚えておいて")
    await world.say("コーヒーについて何か覚えてる？")
    assert await world.say("それ忘れて") == "「コーヒーはブラックが好き」を忘れました。"
    assert world.texts == ["猫の名前はモモ"]


async def test_one_thing_is_forgotten_at_once_and_more_with_a_yes(world: World) -> None:
    for text in ("猫の名前はモモ", "猫は5歳", "誕生日は5月3日"):
        await world.say(f"{text}って覚えておいて")
    deed = world.gateway.grasp("誕生日のことは忘れて")
    assert deed and deed.leave is Leave.GIVEN
    deed = world.gateway.grasp("猫のことは忘れて")
    assert deed and deed.leave is Leave.ASK and deed.details == "・猫の名前はモモ\n・猫は5歳"
    assert await world.say("猫のことは忘れて") == "忘れました。"
    assert world.texts == ["誕生日は5月3日"]
    await world.say("元に戻して")
    assert len(world.texts) == 3
    with pytest.raises(CannotDo, match="何も覚えていません"):
        world.gateway.grasp("犬のことは忘れて")


async def test_what_is_forgotten_is_gone_from_the_talks_as_well(world: World, library: Library) -> None:
    talks = world.memory.talks
    old = [
        turn("京都の宿を探したい", "二条の宿がよさそうです。", ago=200),
        turn("ありがとう", "いいえ。", ago=190),
    ]
    for one in old:
        talks.keep(one)
    talks.put_away(old, "京都の宿を探した。")
    talks.keep(turn("有給っていつまでに出すの？", "3日前までです。"))
    deed = world.gateway.grasp("京都の宿のことは忘れて")
    assert deed and deed.leave is Leave.ASK and "記録 2件" in deed.details
    await world.say("京都の宿のことは忘れて")
    assert library.count(Sort.TALK) == 0 and not talks.that_name("京都")
    assert [one.user for one in talks.lately(3600)] == ["有給っていつまでに出すの？"]


async def test_everything_is_forgotten_only_with_a_yes(world: World, library: Library) -> None:
    await world.say("猫の名前はモモって覚えておいて")
    world.memory.talks.keep(turn("猫が元気ない", "病院に行きましょう。"))
    library.put(Sort.FILE, "a.txt", "a.txt", ["猫の本"], stamp="1", at=1)
    deed = world.gateway.grasp("全部忘れて")
    assert deed and deed.leave is Leave.ASK and "1件" in deed.question and "元には戻せません" in deed.question
    assert await world.say("全部忘れて") == "全部忘れました。"
    assert not world.texts and not world.memory.talks.going_on() and world.fresh
    # The documents of the user are not its own memory.
    assert library.count(Sort.FILE) == 1


async def test_the_talk_of_just_now_is_forgotten(world: World) -> None:
    world.memory.talks.keep(turn("猫が元気ない", "病院に行きましょう。"))
    assert await world.say("今の話は忘れて") == "わかりました。ここまでの話は忘れます。"
    assert world.fresh and not world.memory.talks.lately(3600)


# What the expert can do with it


async def test_the_expert_remembers_and_looks_things_up(world: World, library: Library) -> None:
    said = await world.use("remember", text="妹の誕生日は5月3日", kind="fact")
    assert said == "妹の誕生日は5月3日、と覚えました。"
    await world.use("remember", text="「健太」と呼ぶ", kind="how")
    await world.use("remember", text="いつも短く答える", kind="how")
    assert world.memory.name == "健太" and len(world.texts) == 3
    assert "text に" in await world.use("remember")
    talks = world.memory.talks
    past = [turn("京都の宿を探したい", "二条の宿がよさそうです。", ago=200)]
    talks.put_away(past, "京都の宿を探した。")
    while await library.complete():
        pass
    found = await world.use("recall", about="この前話した旅行の宿")
    assert "二条の宿がよさそうです。" in found and "に話したこと】京都の宿を探した。" in found
    assert "妹の誕生日は5月3日" in await world.use("recall", about="妹の誕生日")
    assert "何も見つかりませんでした" in await world.use("recall", about="量子力学")
    assert await world.use("forget", about="妹の誕生日") == "「妹の誕生日は5月3日」を忘れました。"
    recall = next(tool for tool in world.gateway.tools() if tool.name == "recall")
    deed = await recall.use({"about": "京都"})
    # Pages may have been read then, and somebody else has written those.
    assert isinstance(deed, Deed) and deed.looks and deed.outside


# What matters for an answer


async def test_only_what_matters_is_told(world: World) -> None:
    for text in ("卵アレルギーがある", "コーヒーはブラックが好き", "猫の名前はモモ"):
        await world.say(f"{text}って覚えておいて")
    while await world.memory.complete():
        pass
    known = await world.memory.recollect("何が食べられないんだっけ", outside=False, documents=False)
    assert [fact.partition("（")[0] for fact in known.facts] == ["卵アレルギーがある"] and known.private
    this_month = f"（{datetime.now().year}年{datetime.now().month}月）"
    assert known.facts[0].endswith(this_month)
    known = await world.memory.recollect("富士山の高さは？", outside=False, documents=False)
    assert not known.facts and not known.private
    # Nobody outside gets to know what nobody has allowed.
    known = await world.memory.recollect("何が食べられないんだっけ", outside=True, documents=False)
    assert not known.facts
    # Whoever asks for advice should hear of what they have not thought of.
    known = await world.memory.recollect("今日のおすすめは？", outside=False, documents=False)
    assert len(known.facts) == 3


async def test_without_the_model_the_words_have_to_do(world: World, meant: Meant) -> None:
    meant.there = False
    await world.say("猫の名前はモモって覚えておいて")
    await world.say("コーヒーはブラックが好きって覚えておいて")
    assert not await world.memory.complete()
    known = await world.memory.recollect("猫の名前なんだっけ", outside=False, documents=False)
    assert [fact.partition("（")[0] for fact in known.facts] == ["猫の名前はモモ"]


async def test_a_changed_note_means_something_else(world: World, store: Store) -> None:
    await world.say("猫の名前はモモって覚えておいて")
    assert await world.memory.complete() and not await world.memory.complete()
    await world.say("猫の名前はソラって覚えておいて")
    assert await world.memory.complete()


async def test_a_question_that_only_jarvis_can_answer(world: World) -> None:
    await world.say("私の誕生日は5月3日って覚えておいて")
    assert world.memory.knows("私の誕生日っていつだっけ")
    assert not world.memory.knows("織田信長の誕生日はいつ？")
    assert not world.memory.knows("うちの近くのラーメン屋を教えて")
    assert not world.memory.knows("私の誕生日は雨だった")


async def test_documents_are_quoted_if_they_answer_for_sure(world: World, library: Library) -> None:
    library.put(
        *(Sort.FILE, "rules.pdf", "就業規則.pdf", ["有給休暇は3日前までに申請する。", "制服は貸与する。"]),
        stamp="1",
        at=1,
    )
    while await library.complete():
        pass
    known = await world.memory.recollect("有給って何日前までに申請？", outside=False, documents=True)
    assert known.passages == (("就業規則.pdf", "有給休暇は3日前までに申請する。"),) and known.private
    for outside, documents in ((True, True), (False, False)):
        known = await world.memory.recollect("有給の申請は？", outside=outside, documents=documents)
        assert not known.passages
    known = await world.memory.recollect("猫の名前なんだっけ", outside=False, documents=True)
    assert not known.passages


# What was said


def test_a_turn_is_kept_once_even_with_two_replies(world: World) -> None:
    talks = world.memory.talks
    one = turn("富士山は？", "少し待ってください。", source=Source.QUICK)
    talks.keep(one)
    one.finish("3776メートルです。", Source.EXPERT)
    talks.keep(one)
    ((user, reply),) = [(kept.user, kept.reply) for kept in talks.going_on()]
    assert (user, reply) == ("富士山は？", "3776メートルです。")


def test_what_is_not_worth_keeping(world: World) -> None:
    talks = world.memory.talks
    talks.keep(turn("ありがとう", "どういたしまして。", source=Source.INSTANT))
    talks.keep(turn("電気を消して", "消しました。", source=Source.HANDS))
    talks.keep(turn("暗証番号は1234", "覚えません。", hushed=True))
    assert not talks.going_on()


def test_a_talk_goes_on_after_a_new_start(world: World, store: Store, library: Library) -> None:
    talks = world.memory.talks
    talks.keep(turn("古い話", "はい。", ago=7200, private=True))
    talks.keep(turn("新しい話", "ええ。", ago=60, private=True))
    ((user, private),) = [(kept.user, kept.private) for kept in talks.lately(1800)]
    assert (user, private) == ("新しい話", True)


def test_old_talks_are_thrown_away(world: World, library: Library) -> None:
    talks = world.memory.talks
    for ago in (90 * 86400, 3600):
        talks.put_away([turn("話", "はい。", ago=ago)], "")
    talks.drop_all(before=time.time() - 86400)
    assert library.count(Sort.TALK) == 1


# What is learned from it


async def test_what_is_learned_from_a_talk() -> None:
    reader = Reader(
        {
            "summary": "猫のモモの話をした。",
            "facts": ["モモという猫を飼っている", "犬も飼っている", "暗証番号は1234", "x"],
        }
    )
    talk = [turn("うちの猫、モモっていうんだけど、飼ってから水をよく飲むんだよね", "心配ですね。")]
    learned = await learn(cast(OllamaModel, reader), talk)
    # The rest the user has never said, or it is not to be kept.
    assert learned.facts == ("モモという猫を飼っている",) and learned.summary == "猫のモモの話をした。"
    assert "持ち主: うちの猫、モモっていうんだけど" in reader.asked[0]


async def test_nothing_is_learned_from_nonsense() -> None:
    learned = await learn(cast(OllamaModel, Reader("{oops")), [turn("やあ", "はい。")])
    assert learned.facts == () and learned.summary == ""


# How things are found


async def test_passages_are_found_by_words_and_by_meaning(library: Library, meant: Meant) -> None:
    library.put(
        *(Sort.FILE, "a", "就業規則.pdf", ["有給休暇は3日前までに申請する。", "制服は貸与する。"]),
        stamp="1",
        at=1,
    )
    library.put(Sort.TALK, "b", "旅行の相談", ["京都の宿を探した。"], stamp="", at=2)
    assert library.waiting == 3
    # By the words alone at first
    found = await library.find("有給休暇の申請", (Sort.FILE, Sort.TALK))
    assert found[0].text == "有給休暇は3日前までに申請する。" and WORTH_READING <= found[0].fit <= FITS
    while await library.complete():
        pass
    assert library.waiting == 0
    found = await library.find("休みを取りたい", (Sort.FILE, Sort.TALK))
    assert found[0].text == "有給休暇は3日前までに申請する。" and found[0].fit > FITS
    assert found[0].title == "就業規則.pdf" and found[0].place == "a"
    assert (await library.find("休みを取りたい", (Sort.TALK,)))[:1] != found[:1]
    # What stands there in place of it is found instead.
    library.put(Sort.FILE, "a", "就業規則.pdf", ["有給休暇は5日前までに申請する。"], stamp="2", at=3)
    while await library.complete():
        pass
    found = await library.find("有給休暇の申請", (Sort.FILE,))
    assert [one.text for one in found] == ["有給休暇は5日前までに申請する。"]
    assert library.stamps(Sort.FILE) == {"a": "2"}
    library.drop(Sort.FILE, ["a"])
    assert not await library.find("有給休暇の申請", (Sort.FILE,))
    assert not await library.find("？", (Sort.FILE, Sort.TALK))


async def test_new_passages_are_found_while_more_are_read(library: Library) -> None:
    library.put(Sort.FILE, "a", "a", ["猫の本"], stamp="1", at=1)
    await library.complete()
    assert (await library.find("ペット", (Sort.FILE,)))[0].text == "猫の本"
    with_more = [f"車の本 {number}" for number in range(20)]
    library.put(Sort.FILE, "b", "b", with_more, stamp="1", at=1)
    await library.find("ペット", (Sort.FILE,))
    assert await library.complete() and library.waiting == 4
    assert (await library.find("駐車", (Sort.FILE,)))[0].text.startswith("車の本")


def test_a_text_is_cut_where_a_thought_ends() -> None:
    assert passages("") == []
    assert passages("短い段落。\n\nもう一つ。") == ["短い段落。\nもう一つ。"]
    long = "あ" * 90 + "。"
    pieces = passages((long * 8) + "\n\n次の段落。", 400)
    assert [len(piece) for piece in pieces] == [364, 370] and pieces[1].endswith("次の段落。")
    assert all(len(piece) <= 400 for piece in passages("改行も句点もない長い文字" * 200))
    assert "".join(passages("改行も句点もない長い文字" * 200)) == "改行も句点もない長い文字" * 200


# The model that knows what words mean


def rows(*numbers: float) -> dict[str, Any]:
    return {"embeddings": [[number, *[0.0] * 766, 1000.0] for number in numbers]}


def embedder(http: httpx.AsyncClient) -> OllamaModel:
    return OllamaModel(http, "embedder", {"num_gpu": 0, "num_thread": 4}, "30m")


async def test_the_model_is_asked_in_the_way_it_was_trained(stub: StubServer) -> None:
    stub.routes["POST /api/embed"] = lambda request: rows(*(3.0 for _ in request["input"]))
    async with client(stub.url) as http:
        meaning = Meaning(embedder(http))
        question = await meaning.of_question("猫の名前は？")
        texts = await meaning.of_texts([("", "モモ"), ("猫.txt", "モモは猫")])
        await meaning.close()
    assert question is not None and texts is not None
    # The first 512 numbers, and those as long as one
    assert question.shape == (512,) and texts.shape == (2, 512) and question[0] == 1.0
    asked = [request for path, request in stub.requests]
    assert asked[0]["input"] == ["task: search result | query: 猫の名前は？"]
    assert asked[1]["input"] == ["title: none | text: モモ", "title: 猫.txt | text: モモは猫"]
    assert asked[0]["options"] == asked[1]["options"] == {"num_gpu": 0, "num_thread": 4}
    assert np.allclose(meanings.unpacked([meanings.packed(question)])[0], question)


async def test_nobody_waits_for_a_model_that_is_not_there(stub: StubServer) -> None:
    async with client(stub.url) as http:
        meaning = Meaning(embedder(http))
        assert await meaning.of_question("猫") is None
        assert await meaning.of_question("犬") is None and await meaning.of_texts([("", "猫")]) is None
        await meaning.close()
    assert len(stub.requests) == 1


async def test_a_late_answer_holds_up_one_question_only(
    stub: StubServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(meanings, "_PATIENCE", 0.1)
    late = [0.5]

    def answer(request: Any) -> Any:
        time.sleep(late.pop() if late else 0)
        return rows(1.0)

    stub.routes["POST /api/embed"] = answer
    async with client(stub.url) as http:
        meaning = Meaning(embedder(http))
        began = time.monotonic()
        assert await meaning.of_question("猫") is None
        assert await meaning.of_question("犬") is None and time.monotonic() - began < 0.4
        await asyncio.sleep(0.6)
        assert await meaning.of_question("鳥") is not None
        await meaning.close()


def test_notes_are_short_and_none_is_there_twice(store: Store) -> None:
    notes = Notes(store)
    first = notes.add("  猫の\n名前は  モモ ")
    assert first.text == "猫の 名前は モモ" and first.source is From.SAID
    assert notes.add("猫の 名前は モモ", source=From.TYPED).id == first.id and len(notes.all) == 1
    assert len(notes.add("あ" * 500, Kind.HOW).text) == 200


# What the user writes on a screen


async def test_what_is_written_down(world: World) -> None:
    assert await world.write("  妹の誕生日は\n5月3日 ", shared=True) == "覚えました。"
    # The screens offer a place for it, but it may also be written as it would be said.
    await world.write("コーヒーはブラックが好きだから覚えておいて")
    await world.write("短く答えて")
    await world.write("語尾に「にゃ」をつける", Kind.HOW)
    await world.write("明日は歯医者")
    kept = {note.text: (note.kind, note.shared) for note in world.memory.notes.all}
    tomorrow = datetime.now() + timedelta(days=1)
    assert kept == {
        "妹の誕生日は 5月3日": (Kind.FACT, True),
        "コーヒーはブラックが好き": (Kind.FACT, False),
        "短く答えて": (Kind.HOW, False),
        "語尾に「にゃ」をつける": (Kind.HOW, False),
        f"{tomorrow.month}月{tomorrow.day}日は歯医者": (Kind.FACT, False),
    }
    assert {note.source for note in world.memory.notes.all} == {From.TYPED}
    assert await world.say("今覚えたことを忘れて") and len(world.texts) == 4
    # Nobody reads in the record what it was.
    assert {entry.what for entry, _ in world.gateway.latest()} == {"覚える", "忘れる"}


async def test_what_is_kept_is_corrected(world: World, store: Store) -> None:
    await world.write("妹の誕生日は5月3日")
    await world.write("駐車場は3番")
    first = world.memory.notes.all[0]
    assert await world.write("妹の誕生日は5月4日", shared=True, instead_of=first.id) == "直しました。"
    now = Notes(store).find(first.id)
    assert now and (now.text, now.shared, now.at >= first.at) == ("妹の誕生日は5月4日", True, True)
    assert await world.say("さっきの取り消して") == "元に戻しました。"
    before = Notes(store).find(first.id)
    assert before and (before.text, before.shared) == ("妹の誕生日は5月3日", False)
    # What already stands elsewhere does not stand there twice.
    await world.write("駐車場は3番", instead_of=first.id)
    assert [(note.id, note.text) for note in world.memory.notes.all] == [(first.id, "駐車場は3番")]


@pytest.mark.parametrize("text", ["Wi-Fiのパスワードはabc12345", "カードの暗証番号は1234", " \n "])
async def test_what_cannot_be_written_down(world: World, text: str) -> None:
    with pytest.raises(CannotDo):
        await world.write(text)
    assert not world.texts


async def test_what_was_forgotten_meanwhile_cannot_be_corrected(world: World) -> None:
    await world.write("駐車場は3番")
    (note,) = world.memory.notes.all
    await world.say("覚えてることを全部忘れて")
    with pytest.raises(CannotDo, match="もう忘れています"):
        await world.write("駐車場は4番", instead_of=note.id)


async def test_there_is_one_name_however_it_was_told(world: World) -> None:
    await world.say("太郎さんと呼んで")
    assert world.memory.name == "太郎さん" and world.memory.hide("太郎さん、雨です") == "持ち主さん、雨です"
    await world.write("ボスと呼んで", shared=True)
    assert world.texts == ["「ボス」と呼ぶ"] and world.memory.notes.all[0].kind is Kind.HOW
    # The AI services may know this one.
    assert world.memory.name == "ボス" and world.memory.hide("ボス、雨です") == "ボス、雨です"
    await world.say("さっきの取り消して")
    assert world.memory.name == "太郎さん"


# What JARVIS was asked for


def over(asked: str, answer: str = "", **more: Any) -> ErrandOver:
    usual: dict[str, Any] = {"job": "talk", "who": "gemma4", "seconds": 2.0, "outcome": Outcome.DONE}
    return ErrandOver(asked=asked, answer=answer, **(usual | more))


async def test_what_was_asked_is_kept_and_can_be_forgotten(world: World) -> None:
    history = world.memory.history
    pages = (("天気の例", "https://example.com/"),)
    history.add(over("大阪の天気は？", "晴れです。", job="search", pages=pages))
    history.add(over("猫の餌はどれがいい？", outcome=Outcome.FAILED))
    (cat, weather) = history.latest()
    assert (cat.asked, cat.outcome, cat.answer) == ("猫の餌はどれがいい？", Outcome.FAILED, "")
    assert (weather.job, weather.who, weather.pages) == ("search", "gemma4", pages)
    assert weather.ended - weather.began == pytest.approx(2.0)

    deed = world.gateway.grasp("猫のことは忘れて")
    assert deed and deed.leave is Leave.ASK and "記録 1件" in deed.details
    await world.say("猫のことは忘れて")
    assert [one.asked for one in history.latest()] == ["大阪の天気は？"]
    history.drop_all(before=time.time() - 60)
    assert len(history.latest()) == 1
    await world.say("覚えてることを全部忘れて")
    assert not history.latest()


async def test_what_was_asked_is_crossed_out_on_a_screen(world: World, library: Library) -> None:
    history = world.memory.history
    for asked in ("大阪の天気は？", "猫の餌はどれがいい？", "蓄電池の値段は？"):
        number = history.add(over(asked, f"{asked}の答え"))
        library.put(Sort.RESEARCH, str(number), asked, [f"{asked}の答え"], stamp="", at=time.time())
    battery, cat, _ = history.latest()
    world.memory.drop_request(cat.id)
    assert [one.asked for one in history.latest()] == ["蓄電池の値段は？", "大阪の天気は？"]
    assert str(battery.id) in library.stamps(Sort.RESEARCH) and library.count(Sort.RESEARCH) == 2
    world.memory.drop_requests()
    assert not history.latest() and not library.count(Sort.RESEARCH)
    assert world.news == 2


async def test_with_the_talk_of_just_now_goes_what_was_asked_in_it(world: World) -> None:
    world.memory.history.add(over("昨日の質問", seconds=0.0))
    world.memory.history._store.execute("UPDATE errands SET ended = ended - 86400")
    turn = Turn(1, "秘密の質問")
    turn.reply, turn.source = "秘密の答え", Source.EXPERT
    world.memory.keep(turn)
    world.memory.history.add(over("秘密の質問", "秘密の答え"))
    await world.say("ここまでの会話は忘れて")
    assert [one.asked for one in world.memory.history.latest()] == ["昨日の質問"]
