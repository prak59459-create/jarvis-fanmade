"""What the user wants of the memory of JARVIS, read from their words alone.

Only what is clear down to the last word is understood here. 「それ覚えておいて」 takes
somebody who knows what was said before: that goes to the expert, who has tools for it.
"""

import re
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum, auto

from ..core.text import fold


class Act(StrEnum):
    KEEP = auto()
    # How the user wants to be called, or talked to
    NAME = auto()
    MANNER = auto()
    TELL = auto()
    DROP = auto()
    DROP_LAST = auto()
    DROP_ALL = auto()
    # Not the memory: what was said just now
    DROP_TALK = auto()


@dataclass(frozen=True)
class Order:
    act: Act
    # What is to be kept, or what it is about. Empty for all of it.
    text: str = ""


_ME = r"(?:私|わたし|わたくし|僕|ぼく|俺|おれ|自分|うち|あたし)"
_PLEASE = (
    r"(?:ください|下さい|くれ(?:る|ます|ない|ません)?か?な?|もらえ(?:る|ます|ない|ません)?か?|ほしい(?:な|です)?|欲しい(?:な|です)?"
    r"|お願い(?:します)?|頼む|いい(?:です)?|大丈夫(?:です)?|構わない|かまわない|[ねよ])*"
)
_KEEP = r"(?:覚え|おぼえ|記憶し)(?:て|と)(?:お(?:い(?:て)?|く(?:よう(?:に)?)?)|い(?:て)?|て)?"
_KEPT = re.compile(rf"(?P<what>.+?)[、,\s]*(?:ちゃんと|しっかり|よく)?{_KEEP}{_PLEASE}")
_KEPT_AFTER = re.compile(
    rf"(?:これ|次(?:のこと)?|今から言うこと)?(?:を|は|も)?{_KEEP}{_PLEASE}[、。,:.\s]+(?P<what>.+)"
)
# Somebody would have to know what was said before.
_MEANS_THE_REST = re.compile(
    r"(?:これ|それ|あれ|この|その|あの|ここ|そこ|今の|いまの|さっき|先ほど|今言|今話|上の|前の|全部|何か|なにか)"
)
# 「…だって」, 「…だから」, 「…ってことを」: what only leads over to 「覚えて」
_LEADS_OVER = re.compile(
    r"(?:(?:って|と)(?:いい|言い)ます|(?:って|と)(?:いう|言う)(?:んだ|んです|の|こと)?)?(?:から|ので|んで|けれど|けど|(?<=[だるいたす])[がし])$"
    r"|(?:(?:って|と)(?:いう|言う)?(?:こと|の)?|こと|の)?(?:を|は|も)?$|(?<!か)[よね]$"
)
_COPULA = re.compile(
    r"(?<![んい])(?:なん|なの)?(?:だ|です)$|なの?$|(?<=[うくすつぬぶむるたい])ん(?:だ|です)$"
)
_BEGINS = re.compile(
    rf"^(?:あと|それと|それから|ちなみに|そういえば|実は|じゃあ|では|{_ME}(?:の|は|って|も)|{_ME}(?=、))[、,\s]*"
)

_FROM_NOW_ON = r"(?:これから(?:は|も)?|今後(?:は|も)?|今度から(?:は)?|次から(?:は)?|いつも|ずっと|普段(?:は)?|ふだん(?:は)?|毎回|常に)"
_CALL = re.compile(
    rf"(?:{_FROM_NOW_ON}[、,\s]*)?(?:{_ME}(?:の(?:こと|名前))?(?:は|を)?[、,\s]*)?(?:{_FROM_NOW_ON}[、,\s]*)?"
    rf"(?P<name>[^をはがに、,\s「」]{{1,15}}?)(?:って|と)(?:呼|よ)んで{_PLEASE}"
)
_TALKING = r"(?:答え|こたえ|話し|はなし|しゃべっ|喋っ|返事し|返事をし|言っ|説明し|返し)"
_MANNER = re.compile(
    # 「敬語はやめて」, 「関西弁で話して」 are meant to stay, …
    rf"(?:{_FROM_NOW_ON}[、,\s]*)?(?P<so>(?:もう)?敬語(?:は|を|で)?(?:やめ|使わない|なしにし|話さない|しゃべらない)[てで]"
    rf"|敬語(?:は)?(?:いらない|なしで|なくても?|じゃなくても?)(?={_PLEASE}$)"
    rf"|(?:\S{{1,8}}(?:弁|口調|みたい|風|っぽい(?:話し方|口調)?)|タメ口|ため口|敬語|標準語|フランクな話し方|くだけた話し方)(?:で|に){_TALKING}て"
    rf"|(?:もっと|少し)?(?:フランク|気楽|くだけた(?:感じ|話し方|口調)?|親しげ|丁寧|ていねい|事務的|元気|落ち着いた感じ)に{_TALKING}て"
    r")"
    # … and for the rest the user has to say so.
    rf"|{_FROM_NOW_ON}[、,\s]*(?P<always>\S*?(?:{_TALKING}[てで]|(?:答え|返事|説明|話|言葉|結論|語尾|単位|最後|最初)\S*(?:[てで]|ない[で])))"
)

_AS_USUAL = re.compile(
    rf"(?:話し方|しゃべり方|喋り方|口調)(?:を|は)?(?:元|もと|普通|いつもの?|最初)(?:の話し方)?(?:に|の)(?:戻し|もどし|し)て{_PLEASE}"
    rf"|(?:いつも(?:の|どおりの|通りの)|普通の|元の)(?:話し方|しゃべり方|喋り方|口調)(?:に(?:戻し|し)|で{_TALKING})て{_PLEASE}"
    rf"|(?:普通|ふつう|いつもどおり|いつも通り)に{_TALKING}て{_PLEASE}"
)
_PLAINLY = "敬語を使わず、友達のようにくだけた話し方をする"

_KNOWS = r"(?:覚えて|おぼえて|記憶して|知って)い?(?:る|ます|ますか|るか|るの|た|るっけ|たっけ|るかな)"
_ASKS = r"(?:か|の|よね|かな|っけ|ですか|でしょ|[?？])*"
_WHAT = r"(?:何|なに|どんなこと|どういうこと|どれ(?:くらい|だけ))(?:か|が|を)?"
_SHOW = r"(?:教え|見せ|言っ|聞かせ|読み上げ|確認し|並べ|読ん)[てで]"
_TELL_ALL = re.compile(
    rf"(?:(?:今|いま)?{_ME}?(?:のこと|の情報|について|に関して)?(?:で|は|を|って)?[、,\s]*{_WHAT}{_KNOWS}{_ASKS}"
    rf"|(?:{_ME}(?:のこと|について|に関して)?(?:で|を)?[、,\s]*)?(?:覚えて|おぼえて|記憶して|知って)い?る(?:こと|内容|もの)(?:は|を|って)?(?:全部|ぜんぶ|すべて|一通り)?(?:{_WHAT}{_ASKS}|{_SHOW}{_PLEASE})?"
    rf"|記憶(?:の(?:中身|内容|一覧))?(?:を|は)?(?:全部|ぜんぶ)?(?:{_SHOW}{_PLEASE}|確認したい))"
)
_TELL_ABOUT = re.compile(
    rf"(?P<topic>.+?)(?:について(?:は)?|に関して(?:は)?|のこと(?:は|を|って)?|は|って|を|の)?[、,\s]*"
    rf"(?:(?:何|なに)(?:か)?|ちゃんと)?{_KNOWS}{_ASKS}"
)

_DROP = r"(?:忘れて|わすれて|(?:記憶|メモリ)から(?:消し|削除し|消去し|外し)て)"
_DROPPED = re.compile(rf"(?P<topic>.+?)(?:は|を|も)?[、,\s]*(?:もう)?{_DROP}{_PLEASE}")
_ABOUT_IT = re.compile(
    r"(?:(?:について|に関して|に関する)(?:の?記憶|のこと|覚えて(?:い)?ること)?|のこと|の話|の件|の記憶)$"
)
_CLEARED = re.compile(
    rf"(?:{_ME}の)?(?:記憶|メモリ|覚えて(?:い)?ること)(?:を|は)?(?:全部|ぜんぶ|すべて|全て)?(?:消し|削除し|消去し|リセットし|空にし)て{_PLEASE}"
)
_ALL = re.compile(
    rf"(?:覚えて(?:い)?る(?:こと|もの)(?:は|を)?|記憶(?:は|を)?|{_ME}(?:のこと|について|に関すること)?(?:は|を)?)?(?:全部|ぜんぶ|すべて|全て|何もかも)(?:のこと)?"
    rf"|{_ME}(?:のこと)?|覚えて(?:い)?ること"
)
_LAST = re.compile(
    r"(?:今|いま|さっき|先ほど|最後|直前)(?:に)?(?:の|覚えた(?:こと|の)?|言った(?:こと|の)?)(?:こと|やつ)?|それ|これ"
)
_TALK = re.compile(
    r"(?:今|いま|さっき|ここ|今日)(?:まで)?の(?:話|会話|やりとり|やり取り)(?:は|を)?(?:全部|ぜんぶ)?|(?:今|これ|ここ)までの(?:話|会話|こと)"
)
_NEW_TALK = re.compile(
    rf"(?:会話|話題?)(?:を|は)?(?:リセットし|最初からにし|変え)て{_PLEASE}|(?:話|話題)(?:を|は)?(?:変えよう|変わるけど|変わりますが)|(?:今までの|ここまでの)?会話をリセット"
)

_WEEKDAYS = "月火水木金土日"
_DAYS = {
    **dict.fromkeys(("昨日", "きのう"), -1),
    **dict.fromkeys(("今日", "きょう", "本日"), 0),
    **dict.fromkeys(("明日", "あした", "あす"), 1),
    **dict.fromkeys(("明後日", "あさって"), 2),
}
_DAY = re.compile(
    rf"({'|'.join(sorted(_DAYS, key=len, reverse=True))})([はがのもをにとか、。]|まで|から|より)?"
)
_WEEKDAY = re.compile(r"(今週|来週|再来週|今度)の?([月火水木金土日])曜日?")


def read(text: str, today: date | None = None) -> Order | None:
    """What is to be done with the memory; None if it is not about that, or if the words leave something open."""
    text = text.strip("。、.,!！?？ ")
    if _NEW_TALK.fullmatch(text):
        return Order(Act.DROP_TALK)
    if found := _CALL.fullmatch(text):
        return None if _MEANS_THE_REST.match(found["name"]) else Order(Act.NAME, found["name"])
    if _AS_USUAL.fullmatch(text):
        return Order(Act.MANNER)
    if (found := _MANNER.match(text)) and re.fullmatch(_PLEASE, text[found.end() :]):
        manner = found["so"] or found["always"]
        plainly = manner.startswith(("敬語は", "敬語を", "敬語な", "敬語じ", "もう敬語"))
        return Order(Act.MANNER, _PLAINLY if plainly and "敬語で" not in manner else manner)
    if _CLEARED.fullmatch(text):
        return Order(Act.DROP_ALL)
    if found := _DROPPED.fullmatch(text):
        return _dropped(found["topic"])
    if _TELL_ALL.fullmatch(text):
        return Order(Act.TELL)
    if found := _KEPT_AFTER.fullmatch(text) or _KEPT.fullmatch(text):
        what = _clean(found["what"])
        return Order(Act.KEEP, dated(what, today or date.today())) if _makes_sense(what) else None
    if found := _TELL_ABOUT.fullmatch(text):
        topic = _BEGINS.sub("", found["topic"])
        return Order(Act.TELL, topic) if topic and not _MEANS_THE_REST.match(topic) else None
    return None


def _dropped(topic: str) -> Order | None:
    if _TALK.fullmatch(topic):
        return Order(Act.DROP_TALK)
    if _ALL.fullmatch(topic):
        return Order(Act.DROP_ALL)
    if _LAST.fullmatch(topic):
        return Order(Act.DROP_LAST)
    topic = _ABOUT_IT.sub("", _BEGINS.sub("", topic))
    # 「電気を消すのを忘れて」 is told by somebody who has forgotten something.
    if not topic or _MEANS_THE_REST.match(topic) or topic.endswith("の"):
        return None
    return Order(Act.DROP, topic)


def _clean(what: str) -> str:
    """The thing itself: 「私の誕生日は5月3日だって」 comes to 「誕生日は5月3日」."""
    what = _BEGINS.sub("", what.strip("「」。、.,!！ "))
    what = _LEADS_OVER.sub("", what, count=1).strip("「」。、.,!！ ")
    return _COPULA.sub("", what).strip("「」。、.,!！ ")


def _makes_sense(what: str) -> bool:
    return len(fold(what)) > 2 and not _MEANS_THE_REST.match(what)


def dated(text: str, today: date) -> str:
    """The same with the day itself in place of 「明日」. By next week it would mean another one."""

    def day(at: date) -> str:
        return f"{at.month}月{at.day}日"

    def weekday(found: re.Match[str]) -> str:
        monday = today - timedelta(days=today.weekday())
        weeks = {"今週": 0, "来週": 1, "再来週": 2}
        at = monday + timedelta(days=_WEEKDAYS.index(found[2]) + 7 * weeks.get(found[1], 0))
        return day(at if found[1] in weeks or at >= today else at + timedelta(days=7))

    text = _WEEKDAY.sub(weekday, text)
    return _DAY.sub(
        lambda found: day(today + timedelta(days=_DAYS[found[1]])) + (found[2] or "に"),
        text,
    )


# What the expert should have the tools of the memory for
ABOUT = re.compile(
    r"覚え(?!書|る(?:の|に|べき|必要)|や)|おぼえて|記憶(?!力|喪失|術|媒体)|忘れ(?:て|る|た(?:い|こと)|ない)|呼び方|呼ばない|って呼|話し方|口調"
    r"|(?<!を)敬語(?:で|は|を?(?:使|やめ)|に(?:し|戻)|じゃ|なし|いら)"
    r"|(?:この前|この間|こないだ|前に|以前|昨日|先週|先日|さっき)\S*(?:話し|言っ|相談し|聞い|教え|調べ|頼ん)(?:た|て)|前回|前の話"
)
