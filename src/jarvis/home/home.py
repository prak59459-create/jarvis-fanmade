"""The home, as one of the things that JARVIS has its hands on."""

import logging
import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from ..core.hands import CannotDo, Deed, Tool
from ..core.text import fold
from . import talk
from .deeds import deed
from .link import Link, Status
from .things import MEASURES, WORDS, Thing
from .words import COLOURS, MODES, Act, NotThere, Of, Reader, Setting, Unclear, Wish, can

log = logging.getLogger(__name__)

NOT_THERE = "家電につながりません。Home Assistant が動いているか確認してください。"
REFUSED = "Home Assistant に入れません。「家電をつなぐ」で、もう一度つないでください。"
# The expert reads this much about the home. For the rest it has to ask.
_MOST_LETTERS = 3000


class Home:
    """Understands what is said about the home, and turns it into deeds."""

    own = True

    def __init__(self, link: Link, room: str = "") -> None:
        self.link = link
        self._reader = Reader(lambda: link.house, room)
        self._bystander = Reader(lambda: link.house, room)

    @property
    def can(self) -> Sequence[str]:
        return ("家電の操作",) if self.link.house.things else ()

    @property
    def cannot(self) -> Sequence[str]:
        return () if self.link.house.things else ("家電の操作",)

    @property
    def room(self) -> str:
        """The room in which JARVIS is."""
        return self._reader.room

    @room.setter
    def room(self, name: str) -> None:
        self._reader.room = self._bystander.room = name

    def grasp(self, text: str) -> Deed | None:
        online = self.link.status is Status.ONLINE
        try:
            wishes = self._reader.read(text)
        except (Unclear, NotThere) as why:
            raise CannotDo(str(why) if online else self._missing()) from why
        if not wishes or ("気温" in text and not _outside(wishes[0])):
            # How warm it is out of doors the forecast tells.
            return None
        if not online:
            raise CannotDo(self._missing())
        return deed(self.link, wishes)

    def meant(self, question: str) -> Wish | None:
        """What a question about the home is about. It does not count as something that was said."""
        try:
            wishes = self._bystander.read(question)
        except (Unclear, NotThere) as why:
            raise CannotDo(str(why)) from why
        return wishes[0] if len(wishes) == 1 and wishes[0].act is Act.LOOK else None

    def _missing(self) -> str:
        return REFUSED if self.link.status is Status.REFUSED else NOT_THERE

    def concerns(self, text: str) -> bool:
        if not self.link.house.things:
            return False
        folded = _NOT_MEANT.sub("", fold(text))
        if _FEELS.search(folded):
            return True
        named = any(name in folded for thing in self.link.house.things.values() for name in _names(thing))
        return (named or bool(_NOUNS.search(folded))) and bool(_WANTS.search(folded))

    def surroundings(self) -> str:
        house = self.link.house
        if not house.things or self.link.status is not Status.ONLINE:
            return ""
        lines = talk.listing(house.things.values())
        text = "\n".join(lines)
        if len(text) > _MOST_LETTERS:
            text = (
                "\n".join(line[:200] for line in lines)[:_MOST_LETTERS]
                + "\n（一部だけ。続きは home_state で）"
            )
        now = datetime.now()
        here = f"、ジャービスがいる部屋: {self.room}" if self.room else ""
        return f"家の様子（{now.month}月{now.day}日 {now:%H:%M}{here}）:\n{text}"

    def tools(self) -> Sequence[Tool]:
        if not self.link.house.things:
            return ()
        return (
            Tool(
                "home_control",
                "家電を操作する。複数の家電や部屋を操作するときは、1つずつ何回か呼び出す。",
                self._control,
                {
                    "target": {
                        "type": "string",
                        "description": "何を操作するか。「リビングの照明」「寝室のエアコン」のように、部屋と種類か名前で書く。",
                    },
                    "action": {"type": "string", "enum": list(_ACTIONS), "description": _EXPLAINED},
                    "value": {
                        "type": "string",
                        "description": "set_ で始まる操作の値。明るさ・音量・風量・湿度・開き具合は 0〜100、"
                        f"温度は度、色は {'・'.join(dict.fromkeys(COLOURS.values()))}、"
                        f"運転は {'・'.join(dict.fromkeys(MODES.values()))}。",
                    },
                },
                ("target", "action"),
            ),
            Tool(
                "home_state",
                "家電やセンサーが今どうなっているかを調べる。",
                self._look,
                {
                    "target": {
                        "type": "string",
                        "description": "何を調べるか。「玄関」「リビングのエアコン」「窓」など。",
                    }
                },
                ("target",),
            ),
        )

    def touch(self, id: str, action: str, value: object = None) -> Deed:
        """What comes of a tap on something on a screen."""
        thing = self.link.house.things.get(id)
        if thing is None or action not in _ACTIONS:
            raise CannotDo("それは、もう操作できません。")
        if self.link.status is not Status.ONLINE:
            raise CannotDo(self._missing())
        act, of = _ACTIONS[action]
        settings = []
        if of:
            wanted = _value(of, str(value))
            if wanted is None:
                raise CannotDo(f"{of.value}が正しくありません。")
            settings = [Setting(of, wanted)]
            if wanted == 0 and of in (Of.BRIGHTNESS, Of.SPEED):
                act, settings = Act.OFF, []
        if not can(thing, act, settings):
            raise CannotDo(f"{thing.spoken}は、そうできません。")
        return deed(self.link, [Wish(act, (thing,), thing.spoken, tuple(settings))])

    async def _control(self, filled_in: Mapping[str, Any]) -> Deed | str:
        target, action = str(filled_in.get("target", "")), str(filled_in.get("action", ""))
        if (wanted := _ACTIONS.get(action)) is None:
            return f"「{action}」という操作はありません。使えるのは: {', '.join(_ACTIONS)}"
        act, of = wanted
        settings = []
        if of:
            value = _value(of, str(filled_in.get("value", "")))
            if value is None:
                return f"{action} には、value に{of.value}を書いてください。"
            settings = [Setting(of, value)]
        return deed(self.link, [self._find(target, act, settings)])

    async def _look(self, filled_in: Mapping[str, Any]) -> Deed | str:
        wish = self._find(str(filled_in.get("target", "")), Act.LOOK, ())
        return "\n".join(f"{thing.spoken}: {talk.state(thing)}" for thing in wish.things)

    def _find(self, target: str, act: Act, settings: Sequence[Setting]) -> Wish:
        try:
            # The list that the expert has read says 「シーリングライト（照明）」.
            wish = self._reader.find(_SORT.sub("", target), act, settings)
        except (Unclear, NotThere) as why:
            raise CannotDo(f"{why} 家にあるのは: {self._there()}") from why
        if wish is None:
            raise CannotDo(f"「{target}」が見つかりません。家にあるのは: {self._there()}")
        return wish

    def _there(self) -> str:
        return "、".join(thing.spoken for thing in self.link.house.things.values())[:1000]


_SORT = re.compile(r"[（(][^（）()]*[）)]")


def _outside(wish: Wish) -> bool:
    return any(thing.place and "外" in thing.place.names for thing in wish.things)


def _names(thing: Thing) -> Sequence[str]:
    return [name for name in thing.names if len(name) > 2]


# Words that stand for something at home, as they are after `fold`
_NOUNS = re.compile(
    "|".join(
        re.escape(word)
        for words in (*WORDS.values(), *MEASURES.values())
        for word in sorted(words, key=len, reverse=True)
        if word not in ("門", "曲", "気温", "煙", "ふぁん", "電力", "げーと")
    )
)
# The same letters, and nothing at home
_NOT_MEANT = re.compile(
    "電気(?:代|自動車|料金|工事|会社|回路|屋|店|通信|分解|製品|機関)|"
    "電池(?:交換の仕方|の種類)|窓(?:口|際|側|辺)|鍵(?:となる|盤|っ子|穴)|音楽(?:理論|史|家|大学|の歴史|の授業)|"
    "てれび(?:番組|局|げーむ|どらま|あにめ|しょっぴんぐ)|曲(?:線|がり|げ)|門(?:限|下|番|松|前)|専門|部門|入門|"
    "らいと(?:のべる|にんぐ|ゆーざー)|どあの(?:つくりかた|作り方)|かーてん(?:こーる|の選び方)"
)
# What asks for something to be done, or to be looked at
_WANTS = re.compile(
    "(?:つけ|付け|点け|消し|けし|切っ|切り|開け|あけ|閉め|しめ|閉じ|止め|とめ|入れ|かけ|動かし|まわし|回し|下げ|上げ|"
    "おんに|おふに|明るく|暗く|涼しく|暖かく|強く|弱く|大きく|小さく|静かに|変え|設定し|切り替え|戻し|再生し|流し|"
    "調整し|調節し|運転し|起動し|掃除し|施錠|解錠)|"
    "(?:つい|消え|開い|閉まっ|しまっ|動い|止まっ|かかっ|鳴っ|なっ)(?:て|た)|"
    "っぱなし|忘れ|何度|何%|どうなっ|どんな感じ|状態|様子|おんか|おふか|にして|にしといて"
)
# Nothing is named, but something at home would help.
_FEELS = re.compile(
    "^(?:なんか|何か|ちょっと|少し|すこし|けっこう|結構|今|この部屋|部屋|ここ|寝室|りびんぐ|が|は|、|も)*"
    "(?:暗い|くらい|暗く|まぶしい|眩しい|明るすぎ|暑い|あつい|暑すぎ|寒い|さむい|寒すぎ|蒸し暑い|うるさい|乾燥してる|じめじめ)"
    "(?:る|から|ので|んだけど|んだが|んですけど|のですが|なあ|な|よ|ね|です|かも|気がする|ん|だ|けど|と|思う|どうにかし|なんとかし|て|、|。|!)*$"
)

_ACTIONS: dict[str, tuple[Act, Of | None]] = {
    "on": (Act.ON, None),
    "off": (Act.OFF, None),
    "open": (Act.OPEN, None),
    "close": (Act.CLOSE, None),
    "stop": (Act.STOP, None),
    "lock": (Act.LOCK, None),
    "unlock": (Act.UNLOCK, None),
    "run_scene": (Act.RUN, None),
    "clean": (Act.CLEAN, None),
    "return_to_base": (Act.RETURN, None),
    "play": (Act.PLAY, None),
    "pause": (Act.PAUSE, None),
    "next_track": (Act.NEXT, None),
    "previous_track": (Act.PREVIOUS, None),
    "mute": (Act.MUTE, None),
    "unmute": (Act.UNMUTE, None),
    "set_brightness": (Act.SET, Of.BRIGHTNESS),
    "set_color": (Act.SET, Of.COLOUR),
    "set_temperature": (Act.SET, Of.TEMPERATURE),
    "set_mode": (Act.SET, Of.MODE),
    "set_humidity": (Act.SET, Of.HUMIDITY),
    "set_volume": (Act.SET, Of.VOLUME),
    "set_position": (Act.SET, Of.POSITION),
    "set_speed": (Act.SET, Of.SPEED),
    "set_source": (Act.SET, Of.SOURCE),
}
_EXPLAINED = (
    "on と off は照明・エアコン・テレビなど、open と close はカーテン・ガレージなど、lock と unlock は鍵、"
    "run_scene はシーン。set_ で始まるものには value が要る。"
)


def _value(of: Of, text: str) -> float | str | None:
    if of is Of.COLOUR:
        return COLOURS.get(fold(text))
    if of is Of.MODE:
        return MODES.get(fold(text))
    if of is Of.SOURCE:
        return text or None
    found = re.search(r"-?\d+(?:\.\d+)?", text)
    return float(found[0]) if found else None
