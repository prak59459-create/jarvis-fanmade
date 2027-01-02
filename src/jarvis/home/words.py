"""What the user wants done at home, read from their words alone.

Only what is understood down to the last word is acted on: 「電気を消して」, but not
「電気を消してって言ったのに」. Whatever is left over goes to the expert, who has the
same things to switch as tools.
"""

import re
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum, StrEnum, auto
from typing import Any

from ..core.text import fold
from .things import MEASURES, WORDS, House, Kind, Measure, Place, Thing


class Act(StrEnum):
    ON = "on"
    OFF = "off"
    OPEN = "open"
    CLOSE = "close"
    STOP = "stop"
    LOCK = "lock"
    UNLOCK = "unlock"
    SET = "set"
    RUN = "run"
    CLEAN = "clean"
    RETURN = "return"
    PLAY = "play"
    PAUSE = "pause"
    NEXT = "next"
    PREVIOUS = "previous"
    MUTE = "mute"
    UNMUTE = "unmute"
    LOOK = "look"


class Of(StrEnum):
    """What can be set to a value. The word is what JARVIS calls it."""

    BRIGHTNESS = "明るさ"
    COLOUR = "色"
    TEMPERATURE = "温度"
    MODE = "運転"
    HUMIDITY = "湿度"
    VOLUME = "音量"
    POSITION = "開き具合"
    SPEED = "風量"
    SOURCE = "入力"


@dataclass(frozen=True)
class Setting:
    """One value: to what, or by how much. `to` is a number, or the word for a colour, a mode or a source."""

    of: Of
    to: float | str | None = None
    by: float | None = None


@dataclass(frozen=True)
class Wish:
    """What is to be done with what."""

    act: Act
    things: tuple[Thing, ...]
    # What the user calls them: 「リビングの照明」
    called: str
    settings: tuple[Setting, ...] = ()
    # For a look: what it is about. Nothing: how things are.
    about: "Act | Measure | Of | None" = None
    # The user asks whether it is so (「閉まってる？」), and not only how it is.
    whether: bool = False


class Unclear(Exception):
    """It takes one more word of the user. The message asks for it."""


class NotThere(Exception):
    """The home has nothing like that. The message says so."""


def _heard(things: Iterable[Thing], act: Act) -> list[Thing]:
    """Those of them that make a sound, or would if they were not paused."""
    states = _BUTTONS.get(act, ("playing", "buffering", "on", "paused", "idle"))
    return [thing for thing in things if thing.state in states]


def _each(table: dict[Any, str]) -> dict[str, Any]:
    """Every word by itself, with what it stands for."""
    return {word: means for means, words in table.items() for word in words.split()}


COLOURS: dict[str, str] = _each(
    {
        "赤": "赤 赤色 赤く れっど",
        "青": "青 青色 青く ぶるー",
        "緑": "緑 緑色 ぐりーん",
        "黄色": "黄色 黄色く いえろー",
        "オレンジ": "おれんじ おれんじ色",
        "紫": "紫 紫色 ぱーぷる",
        "ピンク": "ぴんく ぴんく色",
        "水色": "水色",
        "白": "白 白色 白く ほわいと",
        "電球色": "電球色 暖色 暖色系 暖かい色 温かい色 あたたかい色",
        "温白色": "温白色",
        "昼白色": "昼白色",
        "昼光色": "昼光色 寒色 寒色系 涼しい色",
    }
)
MODES: dict[str, str] = _each(
    {"冷房": "冷房", "暖房": "暖房", "除湿": "除湿 どらい", "送風": "送風", "自動": "自動 おーと"}
)


class _Is(Enum):
    """What a word is."""

    PLACE = auto()
    HERE = auto()
    EVERYWHERE = auto()
    NAME = auto()
    KIND = auto()
    EVERY = auto()
    NUMBER = auto()
    HALF = auto()
    COLOUR = auto()
    MODE = auto()
    SOURCE = auto()
    ASPECT = auto()
    MEASURE = auto()
    # More or less of something
    STEP = auto()
    SMALL = auto()
    BIG = auto()
    MOST = auto()
    LEAST = auto()
    ACT = auto()
    # 「オン」 (にして)
    NOUN = auto()
    # 「にして」: whatever was named before
    MAKE = auto()
    # 「ついてる」 and so on: is it?
    STATE = auto()
    # 「消し忘れ」: something may have been left on
    LEFT = auto()
    # 「状態」, 「どう」, 「教えて」
    HOW = auto()
    ASKS = auto()
    ALSO = auto()
    TO = auto()
    LINK = auto()
    PLEASE = auto()


@dataclass(frozen=True)
class _Word:
    kind: _Is
    text: str
    means: Any = None


# Whatever only connects words
_LINKS = """を は が の で と や 、 も
今 今すぐ すぐ すぐに そろそろ じゃあ では ちゃんと 悪いけど ちょっと悪いけど とりあえず やっぱり やっぱ ついでに それから あと
一旦 いったん また もう もう一度 電源 だけ ずつ くらい ぐらい ほど そこの あの その この"""
_PLEASE = """ください 下さい さい くれ くれる くれない くれますか くれませんか くれるかな くれないかな
もらえる もらえますか もらえない もらえませんか もらえないかな もらえるかな もらっていい もらっていいですか もらってもいい
もらってもいいですか いただけますか いただけませんか
ほしい 欲しい ほしいです 欲しいです ほしいな 欲しいな ほしいんだけど 欲しいんだけど ほしいんですけど 欲しいんですけど
おいて おいてください おいてくれる おいてほしい おいてね といて といてください といてくれる といてね みて みてください
ね よ よね な お願い お願いします おねがい おねがいします お願いね お願いできる お願いできますか 頼む 頼むよ 頼みます"""
_EVERY = "全部 ぜんぶ 全て すべて みんな 全部の すべての 全ての どれも 一括で まとめて いっぺんに 残らず"
_EVERYWHERE = "家中 家じゅう 家中の 全室 全部屋 どこも 家 うち 我が家 自宅 家全体 全部の部屋"
_HERE = "部屋 この部屋 ここ こっち こちら お部屋 この辺"

# Verbs, as they stand before 「て」, and what they ask for
_VERBS: dict[Act, str] = {
    Act.ON: "つけ 付け 点け 着け 入れ いれ 点灯し 点灯させ 起動し おんにし おんし 稼働させ 動かし 運転し ともし 灯し",
    Act.OFF: "消し けし 切っ きっ 落とし おとし おふにし おふし 消灯し 消灯させ",
    Act.OPEN: "開け あけ 空け 明け 開い ひらい 開放し 全開にし おーぷんし",
    Act.CLOSE: "閉め しめ 締め 絞め 閉じ とじ 全閉にし 閉ざし",
    Act.LOCK: "施錠し ろっくし 鍵を閉め 鍵をしめ 鍵をかけ 鍵を掛け 鍵かけ 鍵掛け 鍵閉め 鍵しめ",
    Act.UNLOCK: "解錠し 開錠し ろっくを解除し ろっく解除し 鍵を開け 鍵をあけ 鍵を外し 鍵をはずし 鍵開け 鍵あけ",
    Act.STOP: "止め とめ 停止し 停止させ すとっぷし やめ",
    Act.PLAY: "再生し かけ 流し ながし 鳴らし 続きを再生し 再開し",
    Act.PAUSE: "一時停止し ぽーずし",
    Act.NEXT: "飛ばし すきっぷし 次の曲にし 次の曲をかけ 次にし 次の曲に進め",
    Act.PREVIOUS: "前の曲にし 前の曲をかけ 前の曲に戻し",
    Act.MUTE: "みゅーとし みゅーとにし 消音し 消音にし 音を消し 音を切っ",
    Act.UNMUTE: "みゅーとを解除し みゅーと解除し 消音を解除し 音を出し 音を戻し",
    Act.CLEAN: "掃除し お掃除し 掃除をし 掃除させ 掃除機をかけ 掃除機かけ 掃除を始め 掃除を開始し",
    Act.RETURN: "充電に戻し 充電し 充電させ 戻し どっくに戻し 帰らせ ほーむに戻し 基地に戻し",
    Act.RUN: "実行し 開始し 始め はじめ すたーとし 押し おし やっ",
}
_MAKE = "し 変え かえ 変更し 設定し せっとし 切り替え きりかえ 合わせ あわせ なおし 直し"
_NOUNS: dict[Act, str] = {
    Act.ON: "おん",
    Act.OFF: "おふ",
    Act.OPEN: "全開",
    Act.CLOSE: "全閉",
    Act.NEXT: "次の曲 すきっぷ",
    Act.PREVIOUS: "前の曲",
    Act.MUTE: "みゅーと 消音",
    Act.PAUSE: "一時停止",
    Act.LOCK: "施錠 ろっく",
    Act.UNLOCK: "解錠 ろっく解除",
}
_ASPECTS: dict[Of, str] = {
    Of.BRIGHTNESS: "明るさ あかるさ 輝度",
    Of.COLOUR: "色 いろ",
    Of.TEMPERATURE: "設定温度",
    Of.VOLUME: "音量 音 ぼりゅーむ 音の大きさ",
    Of.SPEED: "風量 風 風の強さ 強さ",
    Of.HUMIDITY: "設定湿度",
    Of.SOURCE: "入力",
    Of.MODE: "もーど 運転 運転もーど",
}
_STEPS: dict[tuple[Of | None, int], str] = {
    (Of.BRIGHTNESS, 1): "明るく あかるく",
    (Of.BRIGHTNESS, -1): "暗く くらく",
    (Of.TEMPERATURE, 1): "暖かく あたたかく 温かく あったかく",
    (Of.TEMPERATURE, -1): "涼しく すずしく",
    (Of.SPEED, 1): "強く つよく",
    (Of.SPEED, -1): "弱く よわく",
    (Of.VOLUME, 1): "大きく おおきく うるさく",
    (Of.VOLUME, -1): "小さく ちいさく 静かに",
    (None, 1): "高く 上げ あげ あっぷし",
    (None, -1): "低く 下げ さげ だうんし 下ろし 降ろし おろし",
}
_MUCH: dict[_Is, str] = {
    _Is.SMALL: "少し すこし ちょっと もう少し もうちょっと ちょっとだけ 少しだけ やや 若干 もう少しだけ",
    _Is.BIG: "もっと かなり ずっと だいぶ ぐっと 思いっきり うんと さらに",
    _Is.MOST: "一番 いちばん 最大 最大に 最高 まっくす 目いっぱい めいっぱい ふるぱわー",
    _Is.LEAST: "最小 最小に 最低 みにまむ",
    _Is.HALF: "半分 はんぶん 半分だけ 半分くらい",
}

# Whether something is on, off, open …: what stands before 「ている」 and 「てる」
_STATES: dict[Act, str] = {
    Act.ON: "つい 付い 点い ついたままになっ おんになっ 動い 入っ 点灯し",
    Act.OFF: "消え きえ 切れ おふになっ 止まっ とまっ 消し 消灯し",
    Act.OPEN: "開い あい 空い 開け あけ ひらい 開いたままになっ",
    Act.CLOSE: "閉まっ しまっ 閉じ とじ 閉め しめ",
    Act.LOCK: """施錠され 施錠し ろっくされ 鍵がかかっ 鍵かかっ 鍵が閉まっ 鍵閉まっ 鍵は閉まっ 鍵はかかっ 鍵閉め 鍵を閉め
    鍵かけ 鍵をかけ かかっ""",
}
# 「閉めたっけ」, 「電気消した？」
_DID: dict[Act, str] = {
    Act.ON: "つけた 付けた 点けた 入れた",
    Act.OFF: "消した けした 切った",
    Act.CLOSE: "閉めた しめた 閉じた",
    Act.LOCK: "施錠した 鍵をかけた 鍵かけた 鍵を閉めた 鍵閉めた",
}
_LEFT: dict[Act, str] = {
    Act.ON: "つけっぱなし 付けっぱなし 点けっぱなし つきっぱなし 消し忘れ けし忘れ 消しわすれ",
    Act.OPEN: "開けっぱなし 開きっぱなし あけっぱなし あきっぱなし 閉め忘れ しめ忘れ 閉めわすれ",
}
_HOW = """状態 様子 状況 どう どうなってる どうなっている どうなってます どうなっています どんな感じ 教えて おしえて 知りたい
調べて 確認して 見て 確かめて どれくらい どのくらい 何度 なんど 何% 何ぱーせんと いくつ どこ どれ 何が どこが どれが どの
どの部屋 いくら 何度くらい 何度ぐらい 何度になってる 何度に設定されてる 何度設定 大丈夫 平気"""
_ASKS = """か かな かしら の のか のかな っけ ですか ますか だっけ でしょうか かどうか ない ないか ないかな ないよね なかった
いる います ある あります いない ありますか です になってる になっている になってない だよね よね な ね って いますか た たっけ たかな
てる ている てます ています てますか ていますか てない ていない てないかな てないよね してない してる してないかな してないよね
してないか たか もの ところ 部屋"""
_KANJI = {letter: number for number, letter in enumerate("〇一二三四五六七八九")}
_NUMBER = re.compile(
    r"(?P<number>\d+(?:\.\d+)?|[〇一二三四五六七八九十百]+)(?P<half>度半|半)?(?P<unit>度|℃|%|ぱーせんと|割|段階|段)?"
)
_TIDY = re.compile(r"[。、,.!?！？…・~〜]+$|[。!?！？…]+")

# How long a place or thing is still what 「もっと明るく」 and 「寝室も」 are about
_REMEMBERED = 180.0
# How long JARVIS waits for the word that it asked for
_OPEN = 60.0
# What is meant when only a place is named, or nothing at all, by what is to be done or set
_USUAL: dict[Act | Of, tuple[Kind, ...]] = {
    Act.ON: (Kind.LIGHT,),
    Act.OFF: (Kind.LIGHT,),
    Act.OPEN: (Kind.CURTAIN, Kind.BLIND, Kind.SHUTTER),
    Act.CLOSE: (Kind.CURTAIN, Kind.BLIND, Kind.SHUTTER),
    Act.LOCK: (Kind.LOCK,),
    Act.UNLOCK: (Kind.LOCK,),
    Act.PLAY: (Kind.SPEAKER, Kind.TV),
    Act.PAUSE: (Kind.SPEAKER, Kind.TV),
    Act.NEXT: (Kind.SPEAKER, Kind.TV),
    Act.PREVIOUS: (Kind.SPEAKER, Kind.TV),
    Act.MUTE: (Kind.TV, Kind.SPEAKER),
    Act.UNMUTE: (Kind.TV, Kind.SPEAKER),
    Act.CLEAN: (Kind.VACUUM,),
    Act.RETURN: (Kind.VACUUM,),
    Of.BRIGHTNESS: (Kind.LIGHT,),
    Of.COLOUR: (Kind.LIGHT,),
    Of.TEMPERATURE: (Kind.CLIMATE,),
    Of.MODE: (Kind.CLIMATE,),
    Of.HUMIDITY: (Kind.HUMIDIFIER, Kind.DEHUMIDIFIER),
    Of.VOLUME: (Kind.TV, Kind.SPEAKER),
    Of.POSITION: (Kind.CURTAIN, Kind.BLIND, Kind.SHUTTER),
    Of.SPEED: (Kind.FAN, Kind.VENT, Kind.PURIFIER),
}
# What else a word may mean if the room has nothing that is called so
_ALIKE: dict[Kind, tuple[Kind, ...]] = {
    Kind.CLIMATE: (Kind.HEATER,),
    Kind.CURTAIN: (Kind.BLIND, Kind.SHUTTER),
    Kind.BLIND: (Kind.CURTAIN,),
    Kind.SHUTTER: (Kind.BLIND,),
    Kind.DOOR: (Kind.LOCK, Kind.GARAGE),
    Kind.GATE: (Kind.LOCK,),
    Kind.SPEAKER: (Kind.TV,),
    Kind.FAN: (Kind.VENT,),
}
# What else can be shut in a room without curtains
_TO_SHUT = ((Kind.GARAGE, Kind.GATE), (Kind.LOCK,))
# These are one of many: which one has to be said.
_ONE_BY_ONE = (Kind.PLUG, Kind.BUTTON, Kind.SCENE, Kind.VALVE)
# The rest of the day it is the computer or the web that is asked about these.
_NOT_ONLY_HERE = (Kind.SPEAKER, Kind.TV)
# These words are for what is heard, not for what makes the sound.
_WHAT_PLAYS = ("音楽", "曲", "らじお")
# The states in which there is something that a button could be for. A television that is on may show anything.
_BUTTONS = {
    Act.STOP: ("playing", "buffering", "on"),
    Act.PAUSE: ("playing", "buffering", "on"),
    Act.NEXT: ("playing", "buffering", "on", "paused"),
    Act.PREVIOUS: ("playing", "buffering", "on", "paused"),
}


@dataclass
class _Group:
    """「リビングと寝室の電気」"""

    places: list[Place] = field(default_factory=list)
    everywhere: bool = False
    here: bool = False
    names: list[_Word] = field(default_factory=list)
    kinds: list[_Word] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.places or self.everywhere or self.here or self.names or self.kinds)

    @property
    def named(self) -> bool:
        return bool(self.names or self.kinds)


@dataclass
class _Clause:
    """What stands up to and including one verb."""

    groups: list[_Group] = field(default_factory=lambda: [_Group()])
    every: bool = False
    act: Act | None = None
    settings: list[Setting] = field(default_factory=list)
    aspect: Of | None = None
    amount: _Is | None = None
    number: tuple[float, str] | None = None
    # 「26度に上げて」, and not 「2度上げて」
    exactly: bool = False
    step: tuple[Of | None, int] | None = None
    measure: Measure | None = None
    state: Act | None = None
    asks: bool = False
    also: bool = False

    @property
    def aims(self) -> bool:
        return any(not group.empty for group in self.groups)

    @property
    def acts(self) -> bool:
        return bool(self.act or self.settings or self.step or self.number or self.asks)


@dataclass(frozen=True)
class _Before:
    """What the user wanted last, or what JARVIS still needs a word for."""

    clause: _Clause
    wishes: tuple[Wish, ...]
    at: float


class Reader:
    """Reads what is said about one home, and remembers what it was about last."""

    def __init__(self, house: Callable[[], House], room: str = "") -> None:
        # The room where JARVIS stands, by its name
        self.room = room
        self._house = house
        self._known: House | None = None
        self._words: dict[str, list[_Word]] = {}
        self._longest = 0
        self._before: _Before | None = None
        self._open: _Before | None = None

    def read(self, text: str) -> list[Wish]:
        """What the user wants, one thing after the other; empty if that is not clear beyond doubt.

        Raises Unclear or NotThere if it is clear, but can't be done like that.
        """
        house = self._house()
        if house is not self._known:
            self._known = house
            self._words = _lexicon(house)
            self._longest = max(map(len, self._words))
        folded = fold(text)
        asks = "?" in folded
        folded = _TIDY.sub("", folded).replace(",", "、")
        open_, self._open = self._open, None
        words = self._split(folded) if 0 < len(folded) <= 60 else None
        if not words:
            return []
        clauses = _clauses(words, asks)
        if clauses is None:
            return []
        if open_ and time.monotonic() - open_.at < _OPEN and len(clauses) == 1 and not clauses[0].acts:
            groups = _kept(clauses[0].groups, open_.clause.groups) or open_.clause.groups
            return self._understood([replace(open_.clause, groups=groups, every=clauses[0].every)])
        return self._understood(clauses)

    def forget(self) -> None:
        self._before = self._open = None

    def find(self, words: str, act: Act, settings: Sequence[Setting] = ()) -> Wish | None:
        """What somebody calls by a few words; for the expert, who has read the names. None if nothing is."""
        clause = self._aimed(words)
        if clause is None:
            return None
        clause.act, clause.settings, clause.asks = act, list(settings), act is Act.LOOK
        wishes = self._wishes(clause, None)
        return wishes[0] if wishes else None

    def _aimed(self, words: str) -> _Clause | None:
        house = self._house()
        if house is not self._known:
            self.read(" ")
        split = self._split(_TIDY.sub("", fold(words)))
        clauses = _clauses(split, False) if split else None
        return clauses[0] if clauses and len(clauses) == 1 and not clauses[0].acts else None

    def _understood(self, clauses: list[_Clause]) -> list[Wish]:
        wishes: list[Wish] = []
        for clause in clauses:
            before = _Before(clause, tuple(wishes), 0) if wishes else self._recent()
            if clause.also and not clause.acts:
                # 「寝室も」: the same again, there
                if before is None or not self._before:
                    return []
                clause = replace(self._before.clause, groups=_kept(clause.groups, self._before.clause.groups))
            try:
                found = self._wishes(clause, before)
            except Unclear:
                self._open = _Before(clause, tuple(wishes), time.monotonic())
                raise
            if not found:
                return []
            wishes += found
            self._before = _Before(clause, tuple(found), time.monotonic())
        return wishes

    def _recent(self) -> _Before | None:
        before = self._before
        return before if before and time.monotonic() - before.at < _REMEMBERED else None

    # Words

    def _split(self, text: str) -> list[_Word] | None:
        """All the words, if there is nothing else; the longest first."""
        dead: set[int] = set()

        def rest(at: int) -> list[_Word] | None:
            if at == len(text):
                return []
            if at in dead:
                return None
            for word in self._at(text, at):
                if (after := rest(at + len(word.text))) is not None:
                    return [word, *after]
            dead.add(at)
            return None

        return rest(0)

    def _at(self, text: str, at: int) -> Iterator[_Word]:
        found: list[_Word] = []
        if number := _NUMBER.match(text, at):
            found.append(_Word(_Is.NUMBER, number[0], (_value(number), number["unit"] or "")))
        for length in range(min(self._longest, len(text) - at), 0, -1):
            found += self._words.get(text[at : at + length], ())
        return iter(sorted(found, key=lambda word: -len(word.text)))

    # Things

    def _wishes(self, clause: _Clause, before: _Before | None) -> list[Wish]:
        """One wish for each thing that is done; usually that is one."""
        if clause.asks:
            if not (clause.aims or clause.measure or clause.state or clause.aspect):
                # 「調べて」 alone is about something else.
                return []
            return [self._question(clause)]
        settings = _settings(clause)
        if settings is None:
            return []
        act = clause.act or Act.SET
        groups = [group for group in clause.groups if not group.empty]
        if any(setting.of is Of.MODE for setting in settings):
            # 「暖房」 also means what runs that way.
            if act in (Act.OFF, Act.STOP):
                settings, groups = [], groups or [_Group()]
            for group in groups:
                if not group.named:
                    group.kinds.append(_Word(_Is.KIND, "", Kind.CLIMATE))
        if not groups:
            return self._again(clause, act, settings, before)
        wishes = [self._wish(clause, group, act, settings) for group in groups]
        return [] if None in wishes else [wish for wish in wishes if wish]

    def _again(
        self, clause: _Clause, act: Act, settings: list[Setting], before: _Before | None
    ) -> list[Wish]:
        """Nothing is named: 「もっと明るく」, 「26度にして」, 「消して」."""
        usual = _usual(act, settings)
        if before:
            wishes = []
            for wish in before.wishes:
                if wish.things and all(can(thing, act, settings) for thing in wish.things):
                    wishes.append(_wish(act, wish.things, wish.called, settings))
            if wishes:
                return wishes
        if act in (Act.ON, Act.OFF, Act.STOP, Act.OPEN, Act.CLOSE, Act.RUN) and not settings:
            # 「つけて」 alone can be about anything.
            return []
        group = _Group(here=True)
        things = [thing for thing in self._within(group, usual) if can(thing, act, settings)]
        if not things:
            everywhere = [t for t in self._house().of(*usual) if can(t, act, settings)]
            if len({thing.place for thing in everywhere}) != 1:
                return []
            things = everywhere
        if usual == _USUAL[Of.VOLUME] or act in _BUTTONS:
            # What makes no sound is not meant; and if nothing does, it is the computer.
            things = _heard(things, act)
            if not things:
                return []
        kinds = {thing.kind for thing in things}
        called = _place_of(things) + (things[0].kind.value if len(kinds) == 1 else things[0].name)
        return [_wish(act, things, called, settings)]

    def _wish(self, clause: _Clause, group: _Group, act: Act, settings: list[Setting]) -> Wish | None:
        usual = _usual(act, settings)
        things: list[Thing] | None
        if group.names:
            things = self._by_name(group, act, settings)
            if things and all(thing.kind is Kind.SCENE for thing in things):
                if settings or act not in (Act.ON, Act.SET, Act.RUN):
                    return None
                act = Act.RUN
        elif group.kinds:
            kinds = [word.means for word in group.kinds]
            if group.kinds[0].text == "しゃったー" and not self._within(group, (Kind.SHUTTER, Kind.BLIND)):
                kinds[0] = Kind.GARAGE
            things = self._by_kind(clause, group, kinds, act, settings)
        else:
            if act is Act.RUN or (act is Act.SET and not settings):
                return None
            if act in (Act.OPEN, Act.CLOSE) and not self._within(group, usual):
                # 「ガレージを閉めて」, 「玄関を閉めて」
                usual = next((k for k in _TO_SHUT if self._within(group, k)), usual)
            things = self._by_kind(clause, group, list(usual), act, settings)
        return _wish(act, things, self._called(group, things, clause.every), settings) if things else None

    def _by_name(self, group: _Group, act: Act, settings: Sequence[Setting]) -> list[Thing]:
        house = self._house()
        found: list[Thing] = []
        for word in group.names:
            things = [house.things[id] for id in word.means if id in house.things]
            if group.places:
                things = [t for t in things if t.place in group.places] or things
            elif len({thing.place for thing in things}) > 1 and not group.everywhere:
                here = self._here()
                things = [t for t in things if t.place is here] if here else things
                if len({thing.place for thing in things}) > 1 and act is not Act.LOOK:
                    raise Unclear(f"どの部屋の{things[0].name}ですか。")
            able = [thing for thing in things if can(thing, act, settings)]
            if not able:
                raise NotThere(_cannot(things[0].spoken, act, settings))
            found += able
        return list(dict.fromkeys(found))

    def _by_kind(
        self, clause: _Clause, group: _Group, kinds: list[Kind], act: Act, settings: Sequence[Setting]
    ) -> list[Thing] | None:
        found: list[Thing] = []
        for kind in kinds:
            things = self._within(group, (kind,))
            if not any(can(thing, act, settings) for thing in things):
                things += self._within(group, _ALIKE.get(kind, ()))
            found += things
        able = list(dict.fromkeys(thing for thing in found if can(thing, act, settings)))
        spoken = kinds[0].value
        if act in _BUTTONS and not group.places and all(w.text in _WHAT_PLAYS for w in group.kinds):
            able = _heard(able, act)
            if not able:
                return None
        if not able:
            elsewhere = all(kind in _NOT_ONLY_HERE for kind in kinds) and not group.places
            if (elsewhere and not found) or act is Act.PLAY:
                return None
            if found:
                raise NotThere(_cannot(self._called(group, found, False), act, settings))
            where = "と".join(place.name for place in group.places)
            raise NotThere(
                f"{where}には、{spoken}がありません。" if where else f"{spoken}は、つながっていません。"
            )
        if clause.every or group.everywhere or group.places or act is Act.LOOK:
            if all(kind in _ONE_BY_ONE for kind in kinds) and len(able) > 1 and not clause.every:
                raise Unclear(f"どの{spoken}ですか。")
            return able
        if all(kind in _ONE_BY_ONE for kind in kinds) and len(able) > 1:
            raise Unclear(f"どの{spoken}ですか。")
        if len({thing.place for thing in able}) == 1:
            return able
        here = self._here()
        if near := [thing for thing in able if here and thing.place is here]:
            return near
        if act in (Act.OFF, Act.CLOSE, Act.LOCK, Act.STOP, Act.PAUSE):
            # If only one room has something to turn off, that is the one.
            left = [thing for thing in able if thing.is_known and not is_so(thing, act)]
            if len({thing.place for thing in left}) == 1:
                return left
        raise Unclear(f"どの部屋の{spoken}ですか。")

    def _within(self, group: _Group, kinds: Iterable[Kind]) -> list[Thing]:
        things = self._house().of(*kinds)
        if group.places:
            return [thing for thing in things if thing.place in group.places]
        if group.here and (here := self._here()):
            return [thing for thing in things if thing.place is here]
        return things

    def _here(self) -> Place | None:
        name = fold(self.room)
        return next((place for place in self._house().places if name and name in place.names), None)

    def _called(self, group: _Group, things: Sequence[Thing], every: bool) -> str:
        """What the user has called them, in the words of JARVIS."""
        if group.names:
            if len(things) == 1:
                return things[0].spoken
            return "と".join(dict.fromkeys(thing.spoken for thing in things))
        words = [_kind_word(word) for word in group.kinds]
        if not words:
            words = list(dict.fromkeys(thing.kind.value for thing in things))[:1]
        where = "と".join(place.name for place in group.places)
        if not where and len({thing.place for thing in things}) == 1 and not every:
            where = _place_of(things).removesuffix("の")
        if not where and (every or group.everywhere):
            where = "すべて"
        return (f"{where}の" if where else "") + "と".join(words)

    # Questions

    def _question(self, clause: _Clause) -> Wish:
        house = self._house()
        groups = [group for group in clause.groups if not group.empty] or [
            _Group(here=clause.measure is not None)
        ]
        about: Act | Measure | Of | None = clause.measure or clause.state or clause.aspect
        things: list[Thing] = []
        for group in groups:
            if group.names:
                things += self._by_name(group, Act.LOOK, ())
            elif group.kinds:
                kinds = [word.means for word in group.kinds]
                found = [thing for kind in kinds for thing in self._of(group, kind)]
                if not found:
                    where = "と".join(place.name for place in group.places)
                    what = _kind_word(group.kinds[0])
                    raise NotThere(
                        f"{where}には、{what}がありません。" if where else f"{what}は、つながっていません。"
                    )
                things += found
            elif isinstance(about, Measure):
                things += self._measured(group, about)
            elif about in (Act.ON, Act.OFF):
                things += self._within(group, (Kind.LIGHT, Kind.CLIMATE, Kind.TV, Kind.FAN, Kind.HEATER))
            elif about in (Act.OPEN, Act.CLOSE, Act.LOCK):
                openings = (Kind.DOOR, Kind.WINDOW, Kind.GARAGE, Kind.GATE, Kind.LOCK)
                locks = self._within(group, (Kind.LOCK,)) if about is Act.LOCK else []
                things += locks or self._within(group, openings)
            else:
                things += self._within(group, Kind)
        if not things and isinstance(about, Measure) and not any(group.places for group in groups):
            things = [thing for thing in house.things.values() if _measures(thing, about)]
        if not things:
            where = "と".join(place.name for group in groups for place in group.places)
            raise NotThere(f"{where + 'の' if where else ''}様子を知る手だてがありません。")
        called = self._called(groups[0], things, clause.every)
        return Wish(
            Act.LOOK, tuple(dict.fromkeys(things)), called, about=about, whether=clause.state is not None
        )

    def _of(self, group: _Group, kind: Kind) -> list[Thing]:
        return self._within(group, (kind,)) or self._within(group, _ALIKE.get(kind, ()))

    def _measured(self, group: _Group, measure: Measure) -> list[Thing]:
        """What tells the temperature in a room: a sensor there, or else the air conditioner."""
        things = [thing for thing in self._within(group, Kind) if _measures(thing, measure)]
        sensors = [thing for thing in things if thing.kind is Kind.MEASURE]
        with_sensor = {thing.place for thing in sensors}
        return sensors + [
            thing for thing in things if thing not in sensors and thing.place not in with_sensor
        ]


def _lexicon(house: House) -> dict[str, list[_Word]]:
    """Every word that is known, folded, and what it can mean."""
    words: dict[str, list[_Word]] = {}

    def add(kind: _Is, texts: str | Iterable[str], means: Any = None, ends: Sequence[str] = ("",)) -> None:
        for text in texts.split() if isinstance(texts, str) else texts:
            for end in ends:
                words.setdefault(text + end, []).append(_Word(kind, text + end, means))

    for place in house.places:
        add(_Is.PLACE, place.names, place)
    known = {word for alternatives in WORDS.values() for word in alternatives}
    known |= {name for place in house.places for name in place.names}
    named: dict[str, list[str]] = {}
    for thing in house.things.values():
        for name in thing.names:
            if name not in known and len(name) > 1:
                named.setdefault(name, []).append(thing.id)
        for source in thing.about.get("source_list") or ():
            add(_Is.SOURCE, (fold(str(source)),), str(source))
    for name, ids in named.items():
        add(_Is.NAME, (name,), tuple(ids))
    for kind, alternatives in WORDS.items():
        add(_Is.KIND, alternatives, kind)
    for measure, alternatives in MEASURES.items():
        add(_Is.MEASURE, alternatives, measure)
    for colour, means in COLOURS.items():
        add(_Is.COLOUR, colour, means)
    for mode, means in MODES.items():
        add(_Is.MODE, mode, means)
    for of, texts in _ASPECTS.items():
        add(_Is.ASPECT, texts, of)
    for step, texts in _STEPS.items():
        for text in texts.split():
            # 「明るく」 goes on with 「して」; the others are verbs.
            add(_Is.STEP, text, step, ("",) if text.endswith(("く", "に")) else _TE)
    for much, texts in _MUCH.items():
        add(much, texts)
    for act, texts in _VERBS.items():
        add(_Is.ACT, texts, act, _TE)
    add(_Is.MAKE, _MAKE, None, _TE)
    for act, texts in _NOUNS.items():
        add(_Is.NOUN, texts, act)
    for act, texts in _STATES.items():
        add(_Is.STATE, texts, act, _TEIRU)
    for act, texts in _DID.items():
        add(_Is.STATE, texts, act)
    for act, texts in _LEFT.items():
        add(_Is.LEFT, texts, act)
    for word, texts in _OTHERS.items():
        add(word, texts)
    return words


_TE = ("て", "といて", "ておいて")
_TEIRU = ("てる", "ている", "てます", "ています", "てない", "ていない", "てなかった")
_OTHERS: dict[_Is, str] = {
    _Is.HERE: _HERE,
    _Is.EVERYWHERE: _EVERYWHERE,
    _Is.EVERY: _EVERY,
    _Is.HOW: _HOW,
    _Is.ASKS: _ASKS,
    _Is.ALSO: "も",
    _Is.TO: "に まで",
    _Is.LINK: _LINKS,
    _Is.PLEASE: _PLEASE,
}


def _clauses(words: list[_Word], asks: bool) -> list[_Clause] | None:
    """Puts the words together; None if they make no sense."""
    clauses: list[_Clause] = []
    now = _Clause()
    for at, word in enumerate(words):
        if clauses and word.kind in (_Is.PLEASE, _Is.ASKS) and not (now.aims or now.acts):
            if word.kind is _Is.ASKS and word.text not in ("ね", "な", "よね"):
                return None
            continue
        ends = _add(now, word, words[at + 1] if at + 1 < len(words) else None)
        if ends is None:
            return None
        if ends:
            clauses.append(now)
            now = _Clause()
    if now.aims or now.every or now.acts or now.aspect or now.amount or now.measure:
        if clauses and not now.acts and now.aims and not clauses[-1].aims:
            # 「消して、リビングの電気」
            clauses[-1].groups, clauses[-1].every = now.groups, now.every
        else:
            if asks and not now.acts:
                now.asks = True
            if now.measure and not now.acts:
                # 「部屋の温度」
                now.asks = True
            clauses.append(now)
    if not clauses or any(clause.asks for clause in clauses[:-1]):
        return None
    if asks and not clauses[-1].asks:
        # 「電気つけて？」 is a request all the same, but 「電気？」 is nothing.
        return clauses if clauses[-1].act or clauses[-1].settings or clauses[-1].step else None
    return clauses


def _add(clause: _Clause, word: _Word, after: _Word | None) -> bool | None:
    """Takes in one word; True if the clause ends with it, None if it has no place there."""
    group = clause.groups[-1]
    match word.kind:
        case _Is.PLACE | _Is.HERE | _Is.EVERYWHERE:
            if group.named:
                group = _Group()
                clause.groups.append(group)
            if word.kind is _Is.PLACE:
                group.places.append(word.means)
            elif word.kind is _Is.HERE:
                group.here = True
            else:
                group.everywhere = True
        case _Is.NAME:
            group.names.append(word)
        case _Is.KIND:
            if not any(known.means is word.means for known in group.kinds):
                group.kinds.append(word)
        case _Is.EVERY:
            clause.every = True
        case _Is.NUMBER:
            if clause.number:
                return None
            clause.number = word.means
        case _Is.HALF | _Is.SMALL | _Is.BIG | _Is.MOST | _Is.LEAST:
            clause.amount = word.kind
        case _Is.COLOUR:
            clause.settings.append(Setting(Of.COLOUR, word.means))
        case _Is.MODE:
            clause.settings.append(Setting(Of.MODE, word.means))
        case _Is.SOURCE:
            clause.settings.append(Setting(Of.SOURCE, word.means))
        case _Is.ASPECT:
            clause.aspect = word.means
        case _Is.MEASURE:
            clause.measure = word.means
        case _Is.TO:
            clause.exactly |= clause.number is not None or clause.amount is _Is.HALF
        case _Is.ALSO:
            clause.also = True
        case _Is.STEP:
            clause.step = word.means
            # 「明るく」 goes on with 「して」, 「上げて」 is a verb.
            return not (after and after.kind is _Is.MAKE) and word.text.endswith(("て", "ろ", "う"))
        case _Is.ACT:
            clause.act = word.means
            return True
        case _Is.NOUN:
            clause.act = word.means
        case _Is.MAKE:
            return None if clause.asks else True
        case _Is.STATE | _Is.LEFT:
            clause.state, clause.asks = word.means, True
        case _Is.HOW:
            clause.asks = True
        case _Is.ASKS:
            return (
                None
                if not clause.asks and not clause.measure and word.text not in ("の", "な", "ね")
                else False
            )
        case _Is.LINK | _Is.PLEASE:
            pass
    return False


def _settings(clause: _Clause) -> list[Setting] | None:
    """What is to be set to what; None if that is not clear."""
    settings = list(clause.settings)
    of = clause.aspect or (clause.step[0] if clause.step else None)
    if of is None and clause.measure:
        of = {Measure.TEMPERATURE: Of.TEMPERATURE, Measure.HUMIDITY: Of.HUMIDITY}.get(clause.measure)
        if of is None:
            return None
    kinds = {word.means for group in clause.groups for word in group.kinds}
    if clause.number:
        value, unit = clause.number
        by_unit = _by_unit(unit, of, clause.act, kinds)
        if by_unit is None or (of and by_unit is not of and of is not Of.MODE):
            return None
        if unit == "割":
            value *= 10
        if clause.step and not clause.exactly:
            settings.append(Setting(by_unit, by=value * clause.step[1]))
        else:
            settings.append(Setting(by_unit, value))
        if by_unit is Of.POSITION and clause.act is Act.CLOSE:
            settings[-1] = Setting(by_unit, 100 - value)
        if clause.act in (Act.OPEN, Act.CLOSE):
            clause.act = Act.SET
    elif clause.amount is _Is.HALF:
        of = of or (Of.POSITION if clause.act in (Act.OPEN, Act.CLOSE) else _natural(kinds))
        if of not in (Of.POSITION, Of.BRIGHTNESS, Of.VOLUME, Of.SPEED):
            return None
        settings.append(Setting(of, 50.0))
        clause.act = Act.SET
    elif clause.step or (clause.amount in (_Is.MOST, _Is.LEAST) and not clause.act):
        sign = clause.step[1] if clause.step else (1 if clause.amount is _Is.MOST else -1)
        if clause.step and of is None and (cover := _cover(kinds)):
            # 「シャッターを上げて」
            del cover
            clause.act, clause.step = Act.OPEN if sign > 0 else Act.CLOSE, None
            return settings
        of = of or _natural(kinds)
        if of is None:
            return None
        settings.append(_stepped(of, sign, clause.amount))
    elif clause.aspect and not settings and clause.act not in (Act.ON, Act.OFF, Act.MUTE, Act.UNMUTE):
        return None
    if clause.act in (Act.OPEN, Act.CLOSE, Act.ON) and clause.every and _cover(kinds):
        return settings
    if clause.act is None and not settings:
        # 「映画モードにして」: what a scene is about
        named = any(group.names for group in clause.groups)
        return settings if named else None
    return settings


# What a step is, small and usual and big, and what is the least and the most, if the thing itself does not say
_STEP: dict[Of, tuple[float, float, float]] = {
    Of.BRIGHTNESS: (10, 25, 40),
    Of.TEMPERATURE: (1, 1, 2),
    Of.HUMIDITY: (5, 10, 15),
    Of.VOLUME: (5, 10, 20),
    Of.POSITION: (10, 25, 50),
    Of.SPEED: (10, 25, 50),
}


def _stepped(of: Of, sign: int, amount: _Is | None) -> Setting:
    if amount in (_Is.MOST, _Is.LEAST):
        up = sign > 0
        return Setting(of, float("inf") if up else float("-inf"))
    small, usual, big = _STEP.get(of, (1, 1, 1))
    by = small if amount is _Is.SMALL else big if amount is _Is.BIG else usual
    return Setting(of, by=by * sign)


def _by_unit(unit: str, of: Of | None, act: Act | None, kinds: set[Any]) -> Of | None:
    if unit in ("度", "℃"):
        return of or Of.TEMPERATURE
    if unit in ("%", "ぱーせんと", "割"):
        if of:
            return of
        if act in (Act.OPEN, Act.CLOSE):
            return Of.POSITION
        return _natural(kinds) if kinds else Of.BRIGHTNESS
    # A bare number: 「音量を20にして」, 「エアコンを26にして」
    return of or (_natural(kinds) if kinds else None)


def _natural(kinds: set[Any]) -> Of | None:
    """What it is that goes up and down with a thing."""
    for kind in kinds:
        match kind:
            case Kind.LIGHT:
                return Of.BRIGHTNESS
            case Kind.CLIMATE | Kind.HEATER | Kind.BOILER:
                return Of.TEMPERATURE
            case Kind.TV | Kind.SPEAKER:
                return Of.VOLUME
            case Kind.FAN | Kind.VENT | Kind.PURIFIER:
                return Of.SPEED
            case Kind.HUMIDIFIER | Kind.DEHUMIDIFIER:
                return Of.HUMIDITY
            case Kind.CURTAIN | Kind.BLIND | Kind.SHUTTER | Kind.AWNING:
                return Of.POSITION
    return None


def _cover(kinds: set[Any]) -> bool:
    return bool(kinds) and kinds <= {
        *(Kind.CURTAIN, Kind.BLIND, Kind.SHUTTER, Kind.AWNING, Kind.GARAGE, Kind.GATE),
    }


def _usual(act: Act, settings: Sequence[Setting]) -> tuple[Kind, ...]:
    return _USUAL.get(settings[0].of, ()) if settings else _USUAL.get(act, ())


def _wish(act: Act, things: Sequence[Thing], called: str, settings: Sequence[Setting]) -> Wish:
    kinds = {thing.kind for thing in things}
    if kinds == {Kind.LOCK} or (Kind.LOCK in kinds and act in (Act.LOCK, Act.UNLOCK)):
        act = {Act.CLOSE: Act.LOCK, Act.OPEN: Act.UNLOCK, Act.ON: Act.LOCK}.get(act, act)
    return Wish(act, tuple(things), called, tuple(settings))


def _kept(new: list[_Group], old: list[_Group]) -> list[_Group]:
    """The places of the one with the things of the other."""
    kinds = [word for group in old for word in group.kinds]
    return [replace(group, kinds=group.kinds or list(kinds)) for group in new if not group.empty]


# These are written in Hiragana; whatever else is, was not before `fold`.
_NATIVE = ("あかり", "かぎ", "こたつ", "明かり", "水やり", "湯沸かし器")


def _kind_word(word: _Word) -> str:
    """The word that the user has said, spelled as it should be."""
    if word.text in _NATIVE or not word.text:
        return word.text or str(word.means.value)
    foreign = re.sub(r"[ぁ-ねは-ゖー]{2,}", lambda found: found[0].translate(_KATAKANA), word.text)
    return foreign.replace("tv", "TV")


_KATAKANA = {code: code + 0x60 for code in range(ord("ぁ"), ord("ゖ") + 1)}


def _place_of(things: Sequence[Thing]) -> str:
    places = {thing.place for thing in things}
    place = places.pop() if len(places) == 1 else None
    return f"{place.name}の" if place else ""


def _value(number: re.Match[str]) -> float:
    text = number["number"]
    if text[0].isdigit() and text[0] not in _KANJI:
        value = float(text)
    else:
        value, part = 0.0, 0
        for letter in text:
            if letter in _KANJI:
                part = part * 10 + _KANJI[letter]
            else:
                value += (part or 1) * {"十": 10, "百": 100}[letter]
                part = 0
        value += part
    return value + (0.5 if number["half"] else 0)


def _measures(thing: Thing, measure: Measure) -> bool:
    if thing.kind is Kind.MEASURE:
        return thing.measure is measure
    key = {Measure.TEMPERATURE: "current_temperature", Measure.HUMIDITY: "current_humidity"}.get(measure)
    return key is not None and thing.about.get(key) is not None and thing.kind is not Kind.BOILER


# What a thing can do

_BRIGHT = {"brightness", "color_temp", "hs", "xy", "rgb", "rgbw", "rgbww", "white"}
_COLOURED = {"hs", "xy", "rgb", "rgbw", "rgbww"}
_ON_AND_OFF = (
    "light",
    "switch",
    "input_boolean",
    "fan",
    "humidifier",
    "climate",
    "media_player",
    "water_heater",
)


def can(thing: Thing, act: Act, settings: Sequence[Setting] = ()) -> bool:
    """Whether this can be done with it at all."""
    if not all(_settable(thing, setting) for setting in settings):
        return False
    domain, features = thing.domain, int(thing.about.get("supported_features") or 0)
    match act:
        case Act.LOOK:
            return True
        case Act.SET:
            return bool(settings) or thing.kind is Kind.SCENE
        case Act.ON | Act.OFF:
            if thing.kind is Kind.SCENE:
                return act is Act.ON
            return domain in (*_ON_AND_OFF, "vacuum", "valve")
        case Act.OPEN | Act.CLOSE:
            return domain in ("cover", "lock", "valve")
        case Act.LOCK | Act.UNLOCK:
            return domain == "lock"
        case Act.STOP:
            return domain in (
                "cover",
                "vacuum",
                "media_player",
                "fan",
                "climate",
                "humidifier",
                "switch",
                "input_boolean",
            )
        case Act.PLAY:
            # Only what was begun can go on: JARVIS does not know what else to play.
            return domain == "media_player" and thing.state in ("playing", "paused", "buffering")
        case Act.PAUSE:
            return domain == "media_player"
        case Act.NEXT:
            return domain == "media_player" and bool(features & 32)
        case Act.PREVIOUS:
            return domain == "media_player" and bool(features & 16)
        case Act.MUTE | Act.UNMUTE:
            return domain == "media_player" and bool(features & 8)
        case Act.CLEAN | Act.RETURN:
            return domain == "vacuum"
        case Act.RUN:
            return thing.kind in (Kind.SCENE, Kind.BUTTON) or domain == "vacuum"


def _settable(thing: Thing, setting: Setting) -> bool:
    domain, features = thing.domain, int(thing.about.get("supported_features") or 0)
    match setting.of:
        case Of.BRIGHTNESS:
            return domain == "light" and bool(_BRIGHT & set(thing.about.get("supported_color_modes") or ()))
        case Of.COLOUR:
            modes = set(thing.about.get("supported_color_modes") or ())
            warmth = setting.to in WARMTH or setting.to is None
            return domain == "light" and bool(modes & _COLOURED or (warmth and "color_temp" in modes))
        case Of.TEMPERATURE:
            return domain in ("climate", "water_heater") and bool(features & 1)
        case Of.MODE:
            return domain == "climate" and mode_of(thing, str(setting.to)) is not None
        case Of.HUMIDITY:
            return domain == "humidifier" or (domain == "climate" and bool(features & 4))
        case Of.VOLUME:
            return domain == "media_player" and bool(features & (4 | 1024))
        case Of.POSITION:
            return domain in ("cover", "valve") and bool(features & 4)
        case Of.SPEED:
            return domain == "fan" and bool(features & 1)
        case Of.SOURCE:
            return domain == "media_player" and setting.to in (thing.about.get("source_list") or ())


# White light by its temperature in kelvin
WARMTH = {"電球色": 2700, "温白色": 3500, "白": 5000, "昼白色": 5000, "昼光色": 6500}
_MODES = {
    "冷房": ("cool",),
    "暖房": ("heat",),
    "除湿": ("dry",),
    "送風": ("fan_only",),
    "自動": ("auto", "heat_cool"),
}


def mode_of(thing: Thing, word: str) -> str | None:
    """What Home Assistant calls this way of running, if the thing has it."""
    has = thing.about.get("hvac_modes") or ()
    return next((mode for mode in _MODES.get(word, (word,)) if mode in has), None)


def called_mode(mode: str) -> str:
    """The word for a way of running."""
    return next((word for word, modes in _MODES.items() if mode in modes), mode)


_IS_ON = ("on", "playing", "paused", "idle", "buffering", "cleaning", "returning")


def is_so(thing: Thing, act: Act) -> bool | None:
    """Whether it is already on, off, open … ; None if that is not known or makes no sense."""
    if not thing.is_known:
        return None
    state, domain = thing.state, thing.domain
    if domain == "binary_sensor":
        # 「on」 is an open door, an unlocked lock, somebody who moves.
        opened = state == "on"
        return opened if act in (Act.OPEN, Act.ON, Act.UNLOCK) else not opened
    match act:
        case Act.ON:
            if domain == "person":
                return state == "home"
            if domain in ("climate", "media_player", "water_heater"):
                return state not in ("off", "standby")
            return state in ("open", "opening") if domain == "valve" else state in _IS_ON
        case Act.OFF | Act.STOP | Act.PAUSE:
            if domain == "valve" and act is Act.OFF:
                return state in ("closed", "closing")
            if domain in ("cover", "valve"):
                return state in ("open", "closed")
            if act is Act.PAUSE:
                return state != "playing"
            return state in ("off", "standby", "docked")
        case Act.OPEN | Act.UNLOCK:
            return state in ("open", "unlocked", "opening", "unlocking")
        case Act.CLOSE | Act.LOCK:
            return state in ("closed", "locked", "closing", "locking")
        case Act.PLAY:
            return state == "playing"
        case _:
            return None


_VERB = {
    Act.ON: "つけること",
    Act.OFF: "消すこと",
    Act.OPEN: "開けること",
    Act.CLOSE: "閉めること",
    Act.STOP: "止めること",
    Act.LOCK: "鍵をかけること",
    Act.UNLOCK: "鍵を開けること",
    Act.NEXT: "曲を送ること",
    Act.PREVIOUS: "曲を戻すこと",
    Act.MUTE: "消音にすること",
}


def _cannot(called: str, act: Act, settings: Sequence[Setting]) -> str:
    if settings:
        setting = settings[0]
        if setting.of in (Of.MODE, Of.SOURCE):
            return f"{called}は、「{setting.to}」にできません。"
        if setting.of is Of.COLOUR and setting.to not in WARMTH:
            return f"{called}は、色を変えられません。"
        return f"{called}は、{setting.of.value}を変えられません。"
    return f"{called}は、{_VERB.get(act, 'そうすること')}ができません。"
