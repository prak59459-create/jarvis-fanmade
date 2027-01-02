"""The long-term memory of JARVIS: what the user has told about themself, and what they have talked about.

It is one of the hands, so that the user can say 「覚えておいて」 and 「忘れて」, and it is
the mind that is asked before somebody answers.
"""

import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime
from typing import Any

import numpy as np

from ..core import instant
from ..core.conversation import Turn
from ..core.hands import CannotDo, Deed, Done, Leave, Tool
from ..core.instant import Work
from ..core.mind import Known
from ..store import Store
from . import letters, words
from .history import History
from .learning import SECRET
from .library import FITS, WORTH_READING, Library, Passage, Sort
from .meaning import SIZE, Meaning, Vector, packed, unpacked
from .notes import Kind, Note, Notes, Source, tidy
from .talks import Talks
from .words import Act

# How many facts and passages an answer may need at most
_MOST_FACTS, _MOST_PASSAGES = 8, 2
# Whoever asks for advice may need to be told what nobody has thought of: a dinner, and an allergy.
_FOR_ADVICE = 20
# So much of a topic has to be in a note to be about it.
_ABOUT_IT = 0.6
# Two notes that are so near to each other say the same.
_THE_SAME = 0.85
# So many are read aloud. The rest is on the screen.
_MOST_TOLD = 5
# 「今のは忘れて」 is about what was kept in mind within this time.
_JUST_NOW = 600.0

_NO_SECRETS = "パスワードや暗証番号、カードの番号は、覚えないことにしています。"
_CALLED = re.compile(r"「(.+)」と呼ぶ")
# What there is only one of: a second one is a correction.
_ONLY_ONE = re.compile(
    r"(誕生日|記念日|名前|番号|ナンバー|住所|血液型|身長|体重|年齢|歳|職業|勤め先|会社|学校|駅|型番|サイズ|出身|アドレス|色|曲|食べ物|飲み物)$"
)
_ONE_PLACE = re.compile(r"住ん|勤め|働い|通っ|置い|しまっ|にある")
# Wishes about the way of talking that can't both hold
_MANNERS = (
    re.compile(r"敬語|タメ口|ため口|くだけ|フランク|気楽|親し|丁寧|ていねい|事務的|友達"),
    re.compile(r"短く|長く|詳しく|結論だけ|簡単に|簡潔|手短"),
    re.compile(r"英語|日本語|中国語|韓国語|標準語|弁(?:で|に)"),
)
# 「私の」, 「うちの」 …, and something that is asked about it
_MY_OWN = re.compile(
    r"私|わたし|僕|ぼく|俺|おれ|自分|うち|我が家|妻|夫|嫁|旦那|子供|息子|娘|父|母|兄|弟|姉|妹"
)
_ASKS = re.compile(
    r"[?？]\s*$|っけ|何|なに|いつ|どこ|誰|だれ|どれ|どっち|いくつ|いくら|教えて|(です|ます|ました|でした)か"
)


class Memory:
    own = True
    can: Sequence[str] = ("言われたことを覚えること、忘れること",)
    cannot: Sequence[str] = ()

    def __init__(
        self,
        store: Store,
        library: Library,
        meaning: Meaning,
        *,
        changed: Callable[[], None] = lambda: None,
        cleared: Callable[[], None] = lambda: None,
        start_afresh: Callable[[], None] = lambda: None,
        may_quote: Callable[[], bool] = lambda: True,
    ) -> None:
        self.notes = Notes(store)
        self.talks = Talks(store, library)
        self.history = History(store)
        self._store = store
        self._library = library
        self._meaning = meaning
        self._changed = changed
        # Everything of a kind is gone for good, so it must not be anywhere else either.
        self._cleared = cleared
        # Lets the conversation begin anew
        self._start_afresh = start_afresh
        # Whether the documents may be read
        self._may_quote = may_quote
        # The note that was last spoken of, and when
        self._latest: tuple[int, float] = (0, 0.0)

    # As the mind: what matters for an answer

    def knows(self, text: str) -> bool:
        if not _ASKS.search(text) or not _MY_OWN.search(text):
            return False
        kept = [note.text for note in self.notes.all if note.kind is Kind.FACT and not note.shared]
        return any(letters.likeness(text, note) >= 0.4 for note in kept)

    async def recollect(self, text: str, *, outside: bool, documents: bool) -> Known:
        notes = [note for note in self.notes.all if note.shared or not outside]
        matter = await self._that_matter(text, [note for note in notes if note.kind is Kind.FACT])
        facts = [f"{note.text}（{_month(note.at)}）" for note in matter]
        passages: list[Passage] = []
        if not outside:
            sorts = (Sort.TALK, Sort.FILE) if documents and self._may_quote() else (Sort.TALK,)
            fitting = [one for one in await self._library.find(text, sorts, 6) if one.fit >= FITS]
            passages = [one for one in fitting if one.sort is Sort.FILE][:_MOST_PASSAGES]
            talks = dict.fromkeys((one.at, one.title) for one in fitting if one.sort is Sort.TALK)
            facts += [f"{_when(at)}に話したこと: {title}" for at, title in list(talks)[:_MOST_PASSAGES]]
        return Known(
            manner=tuple(note.text for note in notes if note.kind is Kind.HOW),
            facts=tuple(facts),
            passages=tuple((passage.title, passage.text) for passage in passages),
            private=not outside and bool(facts or passages),
        )

    def hide(self, text: str) -> str:
        name, shared = self._called
        return text.replace(name, "持ち主さん") if name and not shared else text

    def keep(self, turn: Turn) -> None:
        self.talks.keep(turn)

    @property
    def name(self) -> str:
        """What the user wants to be called."""
        return self._called[0]

    @property
    def _called(self) -> tuple[str, bool]:
        """The same, and whether the AI services on the internet may know it, too."""
        for note in self.notes.all:
            if note.kind is Kind.HOW and (called := _CALLED.fullmatch(note.text)):
                return called[1], note.shared
        return "", False

    async def _that_matter(self, text: str, facts: list[Note]) -> list[Note]:
        advice = instant.work_for(text) is Work.ADVISE
        if not facts or (advice and len(facts) <= _FOR_ADVICE):
            return facts
        known = self._vectors()
        there = [note for note in facts if note.id in known]
        meant = await self._meaning.of_question(text) if there else None
        fits = {note.id: _fit_of_words(text, note.text) for note in facts}
        if meant is not None:
            near = np.stack([known[note.id] for note in there]) @ meant
            for note, how_near in zip(there, near, strict=True):
                fits[note.id] = max(fits[note.id], float(how_near))
        best = sorted(facts, key=lambda note: -fits[note.id])
        if advice:
            return best[:_FOR_ADVICE]
        return [note for note in best[:_MOST_FACTS] if fits[note.id] >= WORTH_READING]

    def _vectors(self) -> dict[int, Vector]:
        rows = self._store.execute("SELECT id, vector FROM notes WHERE vector IS NOT NULL").fetchall()
        vectors = unpacked([row["vector"] for row in rows]) if rows else np.zeros((0, SIZE), np.float32)
        return {row["id"]: vector for row, vector in zip(rows, vectors, strict=True)}

    async def has_heard_of(self, fact: str) -> bool:
        """Whether a note says the same already, maybe in other words."""
        if any(letters.share(fact, note.text) > 0.8 for note in self.notes.all):
            return True
        known = self._vectors()
        meant = await self._meaning.of_texts([("", fact)]) if known else None
        return meant is not None and max(float(vector @ meant[0]) for vector in known.values()) > _THE_SAME

    async def complete(self) -> bool:
        """Finds out what the notes mean that are new. False if there is nothing left to do, or no way to."""
        rows = self._store.execute("SELECT id, text FROM notes WHERE vector IS NULL LIMIT 16").fetchall()
        if not rows:
            return False
        vectors = await self._meaning.of_texts([("", row["text"]) for row in rows])
        if vectors is None:
            return False
        with self._store as store:
            store.executemany(
                "UPDATE notes SET vector = ? WHERE id = ? AND text = ?",
                [(packed(v), row["id"], row["text"]) for v, row in zip(vectors, rows, strict=True)],
            )
        return True

    # As one of the hands: what the user wants of it

    def grasp(self, text: str) -> Deed | None:
        order = words.read(text)
        match order and order.act:
            case Act.KEEP:
                assert order
                return self.keep_in_mind(order.text)
            case Act.NAME:
                assert order
                return self._call_them(order.text)
            case Act.MANNER:
                assert order
                return self._talk_like(order.text)
            case Act.TELL:
                assert order
                return self._tell(order.text)
            case Act.DROP:
                assert order
                return self._drop(order.text)
            case Act.DROP_LAST:
                return self._drop_last()
            case Act.DROP_TALK:
                return self._drop_talk()
            case Act.DROP_ALL:
                return self.drop_all()
            case _:
                return None

    def concerns(self, text: str) -> bool:
        return bool(words.ABOUT.search(text))

    def surroundings(self) -> str:
        return ""

    def tools(self) -> Sequence[Tool]:
        about = {"about": {"type": "string", "description": "何についてか。短い言葉で書く。"}}
        return (
            Tool(
                "remember",
                "持ち主に「覚えておいて」と言われたことを、これから先もずっと覚える。頼まれていないことには使わない。",
                self._use_remember,
                {
                    "text": {
                        "type": "string",
                        "description": "覚えること。「妹の誕生日は5月3日」のように、それだけ読んで分かる短い文で書く。",
                    },
                    "kind": {
                        "type": "string",
                        "enum": [Kind.FACT, Kind.HOW],
                        "description": "how は話し方や呼び方の希望、fact はそのほか。",
                    },
                },
                ("text",),
            ),
            Tool(
                "recall",
                "持ち主について覚えていること、前に話したこと、前に調べたことの中から探す。",
                self._use_recall,
                about,
                ("about",),
            ),
            Tool(
                "forget",
                "覚えていることや、前に話したことの記録を消す。",
                self._use_forget,
                about,
                ("about",),
            ),
        )

    def keep_in_mind(self, text: str, source: Source = Source.SAID) -> Deed:
        if SECRET.search(text):
            raise CannotDo(_NO_SECRETS)

        async def do() -> Done:
            older = self._older(text)
            note = self.take_down(text, source)
            said = f"{note.text}、{'に直しました' if older else 'と覚えました'}。"
            return Done(said if len(note.text) <= 40 else "覚えました。", self._undo(note, older))

        return Deed("覚える", do, hushed=True)

    def take_down(self, text: str, source: Source) -> Note:
        """Keeps something in mind. What it corrects is not true any more."""
        older = self._older(text)
        if older:
            note = self.notes.change(replace(older, text=text, source=source, at=time.time()))
        else:
            note = self.notes.add(text, source=source)
        self._spoken_of(note)
        return note

    def write_down(self, text: str, kind: Kind, *, shared: bool, instead_of: int = 0) -> Deed:
        """What the user has written on a screen, as they have written it. It may correct the note of this number."""
        if SECRET.search(text):
            raise CannotDo(_NO_SECRETS)
        before = self.notes.find(instead_of)
        if instead_of and before is None:
            raise CannotDo("それは、もう忘れています。")
        text, kind = _as_it_is_kept(text, kind)
        if not text:
            raise CannotDo("何を覚えるか、書いてください。")
        # There is one name only, and nothing stands there twice.
        named = _CALLED.fullmatch(text)
        gone = [
            note
            for note in self.notes.all
            if note.id != instead_of and (note.text == text or (named and _CALLED.fullmatch(note.text)))
        ]

        async def do() -> Done:
            for note in gone:
                self.notes.remove(note)
            if before:
                how = {"text": text, "kind": kind, "source": Source.TYPED, "shared": shared}
                made = self.notes.change(replace(before, **how, at=time.time()))  # type: ignore[arg-type]
            else:
                made = self.notes.add(text, kind, Source.TYPED, shared=shared)
            self._spoken_of(made)
            return Done("直しました。" if before else "覚えました。", self._undo(made, before, *gone))

        return Deed("覚えたことを直す" if before else "覚える", do, hushed=True)

    def _older(self, text: str) -> Note | None:
        return next((note for note in self.notes.all if _corrects(text, note)), None)

    def _call_them(self, name: str) -> Deed:
        said = f"わかりました。これからは「{name}」とお呼びします。"
        same = [note for note in self.notes.all if _CALLED.fullmatch(note.text)]
        return self._wish_for(f"「{name}」と呼ぶ", said, same, shared=False)

    def _talk_like(self, wish: str) -> Deed:
        """How JARVIS is to talk from now on. Without a wish it is the usual way again."""
        manners = [n for n in self.notes.all if n.kind is Kind.HOW and not _CALLED.fullmatch(n.text)]
        if wish:
            sort = next((sort for sort in _MANNERS if sort.search(wish)), None)
            manners = [note for note in manners if sort and sort.search(note.text)]
        # It tells nothing about the user, and whoever answers has to know it.
        return self._wish_for(wish, "わかりました。これからは、そうします。", manners, shared=True)

    def _wish_for(self, wish: str, said: str, instead_of: Sequence[Note], *, shared: bool) -> Deed:
        async def do() -> Done:
            for note in instead_of:
                self.notes.remove(note)
            made = self.notes.add(wish, Kind.HOW, shared=shared) if wish else None
            self._spoken_of(made)
            return Done(said, self._undo(made, *instead_of))

        return Deed("話し方を覚える", do, hushed=True)

    def _tell(self, topic: str) -> Deed | None:
        found = self._about(topic) if topic else list(self.notes.all)
        if topic and not found:
            # Maybe it was talked about. That takes somebody who can tell what fits.
            return None

        async def do() -> Done:
            if len(found) == 1:
                self._spoken_of(found[0])
            return Done(_told(found, bool(topic)))

        return Deed("覚えていることを確認する", do, looks=True, hushed=True)

    def _drop(self, topic: str) -> Deed:
        notes, talks = self._about(topic), self.talks.that_name(topic)
        errands = self.history.that_name(topic)
        if not (notes or talks or errands):
            raise CannotDo("それについては、何も覚えていません。")

        async def do() -> Done:
            for note in notes:
                self.notes.remove(note)
            self.talks.cross_out(talks)
            self.history.drop(errands)
            self._changed()
            said = f"「{notes[0].text}」を忘れました。" if len(notes) == 1 else "忘れました。"
            return Done(said, None if records else self._undo(None, *notes))

        about = [f"・{note.text}" for note in notes]
        if records := len(talks) + len(errands):
            about.append(f"・話したことや頼まれたことの記録 {records}件（元に戻せません）")
        # One note can be put back. Anything more is worth a second look.
        ask = bool(records) or len(notes) > 1
        return Deed(
            "忘れる",
            do,
            leave=Leave.ASK if ask else Leave.GIVEN,
            question="次のことを忘れてもよろしいですか。",
            details="\n".join(about),
            hushed=True,
        )

    def _drop_last(self) -> Deed:
        id, at = self._latest
        note = self.notes.find(id) if time.monotonic() - at < _JUST_NOW else None
        if note is None:
            raise CannotDo("最近覚えたことはありません。何を忘れるか、言ってください。")
        return self.drop(note)

    def drop(self, note: Note) -> Deed:
        async def do() -> Done:
            self.notes.remove(note)
            self._changed()
            return Done(f"「{note.text}」を忘れました。", self._undo(None, note))

        return Deed("忘れる", do, hushed=True)

    def _drop_talk(self) -> Deed:
        async def do() -> Done:
            if turns := self.talks.going_on():
                self.history.drop_all(since=turns[0].at.timestamp())
            self.talks.drop_going_on()
            self._start_afresh()
            return Done("わかりました。ここまでの話は忘れます。")

        return Deed("ここまでの会話を忘れる", do, hushed=True)

    def drop_all(self) -> Deed:
        async def do() -> Done:
            for note in self.notes.all:
                self.notes.remove(note)
            self.talks.drop_all()
            self.history.drop_all()
            self._library.drop_all(Sort.RESEARCH)
            # What JARVIS has told by itself may hold plans. What the user does not want to hear of stays.
            self._store.execute("DELETE FROM hints WHERE answer != 'never'")
            self._store.commit()
            self._start_afresh()
            self._changed()
            self._cleared()
            return Done("全部忘れました。")

        count = len(self.notes.all)
        question = f"覚えていること{count}件と、これまでに話したことの記録を、全部消してもよろしいですか。"
        sure = "毎日の控えからも消すので、元には戻せません。"
        return Deed("全部忘れる", do, leave=Leave.ASK, question=f"{question}{sure}", hushed=True)

    def drop_request(self, number: int) -> None:
        """Forgets one thing that was asked, and what was found out about it."""
        self.history.drop([number])
        self._library.drop(Sort.RESEARCH, [str(number)])
        self._changed()

    def drop_requests(self) -> None:
        """Forgets all that was ever asked."""
        self.history.drop_all()
        self._library.drop_all(Sort.RESEARCH)
        self._changed()
        self._cleared()

    def _about(self, topic: str) -> list[Note]:
        return [note for note in self.notes.all if letters.share(topic, note.text) >= _ABOUT_IT]

    def _spoken_of(self, note: Note | None) -> None:
        self._latest = (note.id if note else 0, time.monotonic())
        self._changed()

    def _undo(self, made: Note | None, *gone: Note | None) -> Deed:
        async def do() -> Done:
            if made:
                self.notes.remove(made)
            for note in gone:
                if note:
                    self.notes.put_back(note)
            self._changed()
            return Done("元に戻しました。")

        return Deed("覚えたことを元に戻す", do, hushed=True)

    # As the tools of the expert

    async def _use_remember(self, filled_in: Mapping[str, Any]) -> Deed | str:
        text = str(filled_in.get("text", "")).strip()
        if not text:
            return "text に、覚えることを書いてください。"
        if filled_in.get("kind") != Kind.HOW:
            return self.keep_in_mind(text)
        called = _CALLED.search(text)
        return self._call_them(called[1]) if called else self._talk_like(text)

    async def _use_recall(self, filled_in: Mapping[str, Any]) -> Deed:
        about = str(filled_in.get("about", "")).strip()

        async def do() -> Done:
            facts = [note for note in self.notes.all if note.kind is Kind.FACT]
            lines = [f"- {n.text}（{_month(n.at)}に覚えた）" for n in await self._that_matter(about, facts)]
            found = await self._library.find(about, (Sort.TALK, Sort.RESEARCH), 4)
            for passage in found:
                if passage.fit >= WORTH_READING:
                    lines.append(
                        f"【{_when(passage.at)}に{_HOW[passage.sort]}】{passage.title}\n{passage.text}"
                    )
            return Done("\n".join(lines) or f"「{about}」については、何も見つかりませんでした。")

        return Deed("前に話したことを探す", do, looks=True, outside=True, hushed=True)

    async def _use_forget(self, filled_in: Mapping[str, Any]) -> Deed:
        return self._drop(str(filled_in.get("about", "")).strip())


_HOW = {Sort.TALK: "話したこと", Sort.RESEARCH: "調べたこと", Sort.FILE: "書いたこと"}


def _fit_of_words(text: str, note: str) -> float:
    """How well a note fits a question if only the words can tell. That is never sure."""
    return min(FITS, letters.likeness(text, note))


def _as_it_is_kept(text: str, kind: Kind) -> tuple[str, Kind]:
    """「ボスと呼んで」 is kept as 「「ボス」と呼ぶ」, and 「明日」 as the day itself, however it came in."""
    # What is written down is to last: 「短く答えて」 is not meant for one answer only.
    order = words.read(text) or words.read(f"これからは{text}")
    match order and order.act:
        case Act.NAME:
            assert order
            return f"「{order.text}」と呼ぶ", Kind.HOW
        case Act.MANNER if order and order.text:
            return order.text, Kind.HOW
        case Act.KEEP:
            assert order
            return tidy(order.text), kind
    return tidy(text if kind is Kind.HOW else words.dated(text, date.today())), kind


def _corrects(text: str, note: Note) -> bool:
    """Whether somebody who says this means the same thing as before, but with another value."""
    (about, says, now), (before, _, then) = text.partition("は"), note.text.partition("は")
    if note.kind is not Kind.FACT or not says or about != before or now == then:
        return False
    where, there = _ONE_PLACE.search(now), _ONE_PLACE.search(then)
    return bool(_ONLY_ONE.search(about) or (where and there and where[0] == there[0]))


def _told(notes: Sequence[Note], topic: bool) -> str:
    if not notes:
        return "まだ、何も覚えていません。「覚えておいて」と言われたことを覚えます。"
    if topic and len(notes) == 1:
        return f"「{notes[0].text}」と覚えています。"
    latest = [f"{note.text}。" for note in sorted(notes, key=lambda note: -note.at)[:_MOST_TOLD]]
    more = "ほかは、画面の「記憶」で見られます。" if len(notes) > _MOST_TOLD else ""
    return f"覚えているのは、{len(notes)}件です。{''.join(latest)}{more}"


def _month(at: float) -> str:
    day = datetime.fromtimestamp(at)
    return f"{day.year}年{day.month}月"


def _when(at: float) -> str:
    day = datetime.fromtimestamp(at)
    return f"{day.year}年{day.month}月{day.day}日"
