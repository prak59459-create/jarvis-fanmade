"""What the user wants done later, as it is said: timers, alarms, reminders, and whatever waits for its time."""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Protocol

from .. import days, reasons, verbs
from ..agenda import NO_IPAD, Appointment
from ..core import instant, router
from ..core.hands import CannotDo, Deed, Leave
from ..core.router import Job
from . import conditions, events, times
from .conditions import World
from .events import Event
from .rules import Kind, Rule
from .times import DURATION, Every, Found, NoSuchTime, Once, Time, lasts, length


class Hands(Protocol):
    """What JARVIS can do at once (see `core.hands.Hands`)."""

    def grasp(self, text: str) -> Deed | None: ...

    def concerns(self, text: str) -> bool: ...


@dataclass(frozen=True)
class Later:
    """Something for later. When it is due is not worked out yet."""

    rule: Rule
    # What is done at once, and ended then: 「30分だけ暖房をつけて」
    first: Deed | None = None
    # Whether the user has to say yes when it is set: nobody may be there when it is time.
    leave: Leave = Leave.GIVEN
    # They are asked when it is time.
    asks_then: bool = False


@dataclass(frozen=True)
class Asks:
    """Something was left out. `again` puts the answer where it belongs."""

    question: str
    again: Callable[[str], str]


# How a wish ends

PLEASE = (
    r"(?:ください|下さい|くださいね|くれる|くれない|くれますか|くれ|もらえる|もらえない|もらえますか|もらって|(?:ほし|欲し)い(?:です|んだけど|んですけど)?"
    r"|お?いて|ね|よ|な|お願い(?:します)?|頼む|頼みます)*"
)
_SET = (
    r"(?:(?:セット|設定|登録|予約|開始|スタート|用意|追加|作成)(?:を)?(?:し(?:て|とい?て))?"
    r"|(?:かけ|掛け|始め|はじめ|つけ|入れ|作っ|鳴らし|動かし|立て)(?:て|とい?て)"
    r"|お願い(?:します)?|頼む|頼みます|よろしく|ちょうだい|(?:ほし|欲し)い(?:です)?)"
)
_TIMER = r"タイマー"
ALARM = r"(?:アラーム|目覚まし(?:時計)?|めざまし(?:時計)?|モーニングコール)"
_WAKE = r"(?:起こし)(?:て|とい?て)"
_MEASURE = r"(?:時間を)?(?:測っ|計っ|はかっ|図っ|カウント(?:ダウン)?し)(?:て|とい?て)"
_TELL = (
    r"(?:(?:また|もう一度|もう一回|忘れずに|ちゃんと|必ず|一声|ひと声|声で|音で|私に|僕に|俺に|すぐに?|、)*)"
    r"(?:(?:お?知らせ(?:し)?|教え|言っ|伝え|リマインド(?:し)?|思い出させ|通知(?:し)?|声(?:を)?(?:かけ|掛け)|呼ん|アナウンスし|話しかけ|喋っ|しゃべっ"
    rf"|(?:{ALARM}|音|ベル|チャイム|タイマー)(?:を|で)?鳴らし)(?:て|で|とい?て|どい?て){PLEASE}"
    r"|(?:リマインド|リマインダー|お知らせ|通知)(?:を)?(?:お願い(?:します)?|頼む|よろしく)?)"
)
_WANTS = re.compile(
    rf"(?:[てで]|とい?て|どい?て){PLEASE}$"
    rf"|(?:お願い|頼む|よろしく|セット|設定|予約|登録|リマインド|リマインダー|お知らせ|通知|{_TIMER}|{ALARM})(?:し?ます|です|ね|よ)*$"
    rf"|(?:{_TIMER}|{ALARM}).*(?:分|時|半|秒|時間)[にで]?(?:です|だ|ね|よ)*$"
    r"|(?:くれる|くれない|もらえる|もらえない|(?:ほし|欲し)い)(?:です|ですか|かな|か|の|んだけど|んですけど)*$"
)
_JUST_TELL = re.compile(_TELL)
# 「薬を飲むって教えて」, 「ゴミを出すのを忘れないように言って」, 「休憩するように言って」
_TOLD = re.compile(
    r"(?P<what>.+?)(?:だ?(?:って|と)(?:いうこと(?:を)?)?|(?:という)?(?:こと|の)(?:を)?|(?<=[うくぐすつぬぶむるい])ように?|を|の|、)*"
    rf"(?:忘れない(?:ように|で(?:って)?)|忘れず(?:に)?)?{_TELL}"
)
_LINKED = re.compile(
    rf"(?:って|と|ということ|こと|のを|よう|ように|忘れない.*|忘れず.*)(?:を|に)?(?:、)?{_TELL}$"
    rf"|(?:リマインド|リマインダー|思い出させ|お知らせ|通知|声(?:を)?かけ)(?:し?[てで])?(?:を)?{_SET}?{PLEASE}$"
)
_REMINDER = re.compile(
    rf"(?P<what>.+?)(?:の|を|って|、)*(?:リマインド|リマインダー|お知らせ|通知)(?:を|の)*(?:{_SET}{PLEASE})?"
)
# 「10分後に加湿器もつけてほしいのと、洗濯機が終わったら教えて」: more than one thing, or something that has to happen
# first. What is not understood to the last word is left to the expert.
_MORE = re.compile(
    r"^(?:と|や|か|・|、)*\d+(?:時|分)|前の日|前日|当日|翌日|次の日|その(?:前|後|あと)|(?<!だっ)(?:たら|だら)|れば"
    r"|(?:の|る|い)と、|それと|それから|ついでに|(?:から|ので|けど|し)、|(?:前|後|あと|とき)に"
)
# 「教えてほしいのと、…」
_TWO = re.compile(r"(?:ほしい|欲しい|くれる|もらえる)の?と、")
# A word of the user's own, and not what JARVIS would say
_LITERALLY = re.compile(r"(?:って|と)(?:、)?(?:言っ|伝え|話しかけ|喋っ|しゃべっ|声(?:を)?(?:かけ|掛け))")

# What is done right now: 「明日の10時にどこに行けばいいか教えて」
_ASKS = re.compile(
    r"何|なに|どこ|どう(?!か)|いつ|誰|だれ|どれ|どの|どっち|どちら|どんな|なぜ|いくら|いくつ|[?？]"
)
_ANSWERS = re.compile(
    rf"(?:教え|調べ|聞かせ|話し|見せ|読ん|読み上げ|言っ|伝え|知らせ|報告し|まとめ|要約し|確認し)[てで]{PLEASE}$"
)
# Nobody wants to be reminded of these: 「英単語の意味を教えて」, but 「薬を教えて」.
_INFORMATION = re.compile(
    r"(?:意味|由来|語源|歴史|理由|原因|コツ|こつ|秘訣|方法|しかた|仕方|おすすめ|オススメ|お薦め|お勧め|レシピ|あらすじ|内容|結末|違い|特徴"
    r"|主題歌|歌詞|曲|主演|キャスト|出演者|作者|著者|有名人|芸能人|名物|特産|名前|読み|英語|発音|時刻|値段|価格|料金|相場|場所|住所|お?店"
    r"|カロリー|栄養|成分|材料|効果|効能|症状|対策|種類|一覧|ランキング|順位|結果|スコア|人口|面積|高さ|長さ|重さ|距離|速さ|深さ|広さ|大きさ"
    r"|ニュース|情報|評判|口コミ|人気|流行|ルール|定義|概要|要点|例文|ことわざ|四字熟語|雑学|豆知識|名言|花言葉|誕生石|占い|運勢|天気|気温)"
    rf"(?:を|は|って|、)*(?:教え|言っ|伝え|知らせ)[てで]{PLEASE}$"
)
# 「明日から毎日7時に」
_FROM = re.compile(
    rf"(?P<first>{days.WORD}|{days.WEEKDAY}|{days.DATE}|今夜|今晩|明朝|来週|再来週|来月)から(?:は|ずっと|、)*(?=毎|平日|週末|土日|いつも)"
)
_ALWAYS = re.compile(r"^(?:これから|今後|以後|今度から|次から|いつも)(?:ずっと)?(?:は|も|、)*")

# 「7時のアラーム」 is one at seven.
_OF_ONE = re.compile(rf"(?<=[時分半朝晩夜後日曜出り前])の(?={ALARM}|{_TIMER}|リマイン|お?知らせ|通知)")
_SET_TO = re.compile(r"(?<=[時分半])で(?=、?(?:セット|設定|お願い|かけ|掛け|鳴ら))")
# 「明日起こして」
_PART_OF_IT = r"の?(?:朝|昼|夕方|夜|晩)"
_GOES_ON = r"(?!から|まで|以)(?=[^のはもがをに、\d〇一二三四五六七八九十朝昼夕夜晩午正早深])"
_BARE_DAY = re.compile(
    rf"^(?:{days.WORD}(?:{_PART_OF_IT})?|今夜|今晩|明朝|明晩"
    rf"|(?:{days.WEEKDAY}|{days.DATE})(?:{_PART_OF_IT}|(?={_WAKE}|{ALARM}|{_TIMER}|{_TELL}))){_GOES_ON}"
)
# What follows a day of the week or of the month may belong to it: 「日曜大工」, 「金曜ロードショー」, 「15日締め」.
_BARE_DATE = re.compile(rf"^(?:{days.WEEKDAY}|{days.DATE}){_GOES_ON}")
_UNTIL = re.compile(r"(?<=[時分半後前出り])まで(?!に)(?:の間)?(?:は|だけ|ずっと|、)*")
_FOR = re.compile(rf"{DURATION}(?:間)?(?:だけ|ほど|くらい|ぐらい)?(?![後前ごお毎経たでのにもか以])(?:は|、)?")

# What is left of a timer or an alarm when all that is known is taken away is its name.
_KNOWN = re.compile(rf"(?:{_TIMER}|{ALARM}|{_WAKE}|{_MEASURE}|{_SET}|(?<=\|)し(?:て|とい?て)){PLEASE}")
_BEFORE_A_NAME = re.compile(
    r"^(?:の|で|に|を|は|、|です|だ|間|だけ|ほど|くらい|ぐらい|ぶん|後)+(?!$)|^(?:私を|僕を|俺を|自分を|じゃあ|まず|次に|次は|新しく|新しい|ちょっと|今から|いまから|これから|あと|もう|一応|念のため|ごめん|、)+"
)
_BEHIND_A_NAME = re.compile(
    r"(?:の|で|に|を|は|が|と|、|です|だ|よ|ね|用|用の|用に|ため|ための|ために|間|だけ|ほど|くらい|ぐらい|ぶん|後)+$"
)
_NO_NAME = re.compile(
    r"\d(?:時|分)|を|が(?!ら)|から$|けど|ので$|[?？]|何|なに|どう|いくつ|誰|どこ|いつ|なぜ|っけ|[しっいえけげせべめれきじ]て|[んい]で(?!す)|ます|です|まし|った$|した$|する$|ない$|[いきぎしちにびみりえけげせぜてでねべめれ]方"
)
_LONGEST_NAME = 12

_GETS_UP = re.compile(
    r"に?起き(?:たい|る|な(?:いと|きゃ|くちゃ|ければ|くては)(?:いけない|だめ|ならない|まずい)?)$"
)

# What ends a deed: 「30分だけ暖房をつけて」
_ENDED_BY = [
    (re.compile(f"(?P<name>.*){done}$"), end)
    for done, end in (
        ("の音を消す", "の音を出して"),
        ("の音を出す", "の音を消して"),
        ("を消音にする", "のミュートを解除して"),
        ("の消音をやめる", "を消音にして"),
        ("を一時停止する", "を再生して"),
        ("を再生する", "を一時停止して"),
        ("再生を止める", "再生して"),
        ("再生する", "再生を止めて"),
        ("をつける", "を消して"),
        ("を消す", "をつけて"),
        ("を開ける", "を閉めて"),
        ("を閉める", "を開けて"),
        # An air conditioner is turned on by what it is to do.
        ("を.*(?:暖房|冷房|除湿|送風|度).*にする", "を消して"),
    )
]
_TURNS_ON = re.compile("(?:つけ|付け|入れ|かけ|動かし|運転し)(?:て|とい?て)")
# Whoever wants one of these done later is asked when it is time, and not before.
_ASKED_THEN = ("locks", "delete", "commands")
_A_PLAN = re.compile(rf"(?P<what>.+?)(?:の|が始まる|がある|、)*{DURATION}前(?:に|になったら|、)*{_TELL}")
_PLANS = re.compile(r"予定|用事|会議|打ち合わせ|ミーティング|授業|試験|面接|歯医者|病院|約束|アポ")
_ANY_PLAN = re.compile(r"(?:私の|僕の|俺の)?(?:次の|今度の|今日の|明日の)*(?:予定|用事|約束)?")
# 「妹の誕生日は5月3日、覚えておいて」 is done at once, whatever day it names.
_TO_KEEP = re.compile(rf"(?:覚え|おぼえ|記憶し)(?:て|とい?て){PLEASE}$")
# 「洗濯機が終わったら」, 「荷物が届いたとき」
_ON_A_CONDITION = re.compile(r"(?:[ただ]ら|[たるい](?:とき|時)に?|たびに?|[えけげせてねべめれ]ば)$")


class Reader:
    """Reads one sentence. It asks the other hands of JARVIS what is to be done then."""

    def __init__(
        self,
        hands: Hands,
        world: World,
        *,
        here: Callable[[], tuple[float, float] | None] = lambda: None,
        plans: Callable[[], Sequence[Appointment] | None] = lambda: None,
    ) -> None:
        self._hands = hands
        self._world = world
        # Latitude and longitude, if they are known
        self._here = here
        self._plans = plans

    def read(self, said: str, now: datetime) -> Later | Asks | None:
        """What is to be done later; None if it is nothing of that kind. Raises CannotDo."""
        text = times.tidy(said)
        if not _WANTS.search(text) or _TO_KEEP.search(text):
            return None
        begins = _FROM.search(text)
        if begins:
            text = text[: begins.start()] + text[begins.end() :]
        try:
            found = self._read(text, now)
            if begins and isinstance(found, Later):
                _check_the_first(found.rule, begins["first"], now)
        except NoSuchTime as why:
            raise CannotDo(str(why)) from why
        return replace(found, rule=replace(found.rule, asked=said)) if isinstance(found, Later) else found

    def _read(self, text: str, now: datetime) -> Later | Asks | None:
        if parts := reasons.split(text):
            event = events.read(parts[0], now)
            wish = event.place(parts[1])
            if not wish:
                # It counts from something of which nobody has said when it is.
                return None
            found = self._for_a_reason(parts[0], event, wish, now)
            if isinstance(found, Asks) and (up := _GETS_UP.search(parts[0])):
                # 「7時に起きたいから起こして」
                found = self._for_itself(f"{parts[0][: up.start()]}に{parts[1]}", now) or found
            if found:
                return found
        return self._for_itself(text, now)

    def _for_itself(self, text: str, now: datetime) -> Later | Asks | None:
        text = _BARE_DAY.sub(r"\g<0>、", _SET_TO.sub("に", _OF_ONE.sub("に", text)))
        if _LINKED.search(text):
            text = _BARE_DATE.sub(r"\g<0>、", text)
        for read in (
            self._when_it_happens,
            self._timer,
            self._alarm,
            self._before_a_plan,
            self._for_a_while,
            self._at_its_time,
        ):
            if found := read(text, now):
                return found
        return None

    def _for_a_reason(self, why: str, event: Event, wish: str, now: datetime) -> Later | Asks | None:
        """「明日は早いから、6時に起こして」, 「10時から会議があるから、10分前に教えて」"""
        found = self._for_itself(wish, now)
        if not isinstance(found, Later):
            return found
        rule = found.rule
        if rule.kind is Kind.TASK and not rule.deed:
            # Whoever does it then should know why.
            return replace(found, rule=replace(rule, text=f"{why}から、{rule.text}"))
        if rule.text or rule.waits_for_something:
            return found
        today = rule.when.at.date() if isinstance(rule.when, Once) else None
        if rule.kind is Kind.TIMER and (duty := event.duty(today)):
            return replace(found, rule=replace(rule, kind=Kind.REMINDER, text=duty))
        if rule.kind is Kind.REMINDER:
            return replace(found, rule=replace(rule, text=event.told(today)))
        return found

    def planned(self, when: str, kind: Kind, text: str, always: bool, now: datetime) -> Later:
        """The same from its parts, as the expert has put it. Raises CannotDo."""
        said = times.tidy(when)
        if found := conditions.read(f"{said}、教えて", self._world):
            rule = Rule(kind, found.condition, text, found.called, always or found.always, found.hours)
        else:
            try:
                at = self._find(said if said.endswith("に") else f"{said}に", now, wakes=kind is Kind.ALARM)
            except NoSuchTime as why:
                raise CannotDo(str(why)) from why
            if at is None and _ON_A_CONDITION.search(said):
                raise CannotDo(
                    f"「{when}」は、分かりません。それを知らせてくれる家電やセンサーが、つながっていないからです。"
                )
            if at is None:
                raise CannotDo(
                    f"「{when}」がいつのことか、分かりません。「10分後」「明日の7時」のように書いてください。"
                )
            rule = Rule(kind, at.time, text)
        rule = replace(rule, asked=f"{when}、{text}" if text else when)
        return self._later(rule, self._hands.grasp(text) if kind is Kind.TASK else None)

    def timed(self, when: Every, text: str) -> Later | None:
        """Something that is done at once if somebody says it, and is to be done at these times."""
        try:
            deed = self._hands.grasp(text)
            return self._later(Rule(Kind.TASK, when, text, asked=text), deed) if deed else None
        except CannotDo:
            return None

    def _find(self, text: str, now: datetime, *, wakes: bool = False) -> Found | None:
        """The time in a text. The day and the hour may stand apart: 「明日のアラームは7時に」."""
        always = _ALWAYS.match(text)
        found = times.find(text, now, wakes=wakes, here=self._here())
        if found and found.vague and (more := times.find(text[found.end :], now, wakes=wakes)):
            clock = text[found.end + more.begin : found.end + more.end]
            both = f"{text[found.begin : found.end].rstrip('に、は')}の{clock}"
            whole = None if more.vague else times.find(both, now, wakes=wakes)
            if whole and not whole.vague:
                # What stands between them is left where it is.
                apart = (found.end + more.begin, found.end + more.end)
                return Found(whole.time, found.begin, found.end, apart=apart)
        if found and always and isinstance(found.time, Once) and not found.time.after:
            at = found.time.at
            return Found(Every(at.hour, at.minute), always.start(), found.end, found.vague)
        return found

    # What rings

    def _timer(self, text: str, now: datetime) -> Later | Asks | None:
        measures = re.search(_MEASURE, text)
        if _TIMER not in text and not measures:
            return None
        long = re.search(DURATION, text)
        if long and (seconds := lasts(long.groupdict())):
            name = _name(_without(text, long.span()))
            time = Once(now + timedelta(seconds=seconds), seconds)
            return None if name is None else Later(Rule(Kind.TIMER, time, name))
        if measures:
            # 「体温を測って」
            return None
        found = self._find(text, now)
        name = _name(found.without(text, "|") if found else text)
        if name is None:
            return None
        if found:
            return Later(Rule(Kind.ALARM, found.time, name))
        timer = f"{name}のタイマー" if name else "タイマー"
        return Asks("何分のタイマーにしますか。", lambda answer: f"{timer}を{answer}")

    def _alarm(self, text: str, now: datetime) -> Later | Asks | None:
        wakes = bool(re.search(_WAKE, text))
        if not wakes and not re.search(ALARM, text):
            return None
        found = self._find(text, now, wakes=True)
        rest = found.without(text, "|") if found else text
        if wakes and re.search(rf"(?<!私)(?<!僕)(?<!俺)(?<!自分)を{_WAKE}", rest):
            # 「娘を起こして」
            return None
        name = _name(rest)
        if name is None:
            return None
        if found and not found.vague:
            return Later(Rule(Kind.ALARM, found.time, name))
        day = text[found.begin : found.end].rstrip("に、は") if found else ""
        return Asks(
            "何時に起こしますか。" if wakes else "何時に鳴らしますか。",
            lambda answer: f"{day}{'の' if day else ''}{answer.rstrip('に')}に{rest}",
        )

    # What is said, or done

    def _at_its_time(self, text: str, now: datetime) -> Later | None:
        found = self._find(text, now)
        if found is None:
            return None
        once = isinstance(found.time, Once)
        rest = found.without(text)
        what = self._of_what_comes(rest, found.time, now) or self._what(rest)
        if what is None:
            return None
        kind, words, deed = what
        if kind is Kind.TASK and once and (deed is None or deed.looks):
            soon = isinstance(found.time, Once) and found.time.after
            if found.vague or (not soon and _ASKS.search(words)):
                # 「明日、傘がいるか教えて」 wants to know it now.
                return None
        belongs = found.vague and words and text[found.end - 1] not in "に、"
        if belongs and deed is None and not _LINKED.search(rest):
            # 「毎日新聞の社説を教えて」, 「平日ランチのおすすめを教えて」
            return None
        if kind is Kind.REMINDER and not words and isinstance(found.time, Once) and found.time.after:
            return Later(Rule(Kind.TIMER, found.time))
        return self._later(Rule(kind, found.time, words), deed)

    def _when_it_happens(self, text: str, now: datetime) -> Later | None:
        found = conditions.read(text, self._world)
        if found is None:
            return None
        rest, after = found.rest, 0.0
        if (soon := times.find(rest, now)) and isinstance(soon.time, Once) and soon.time.after:
            rest, after = soon.without(rest), soon.time.after
        what = self._what(rest)
        if what is None:
            return None
        kind, words, deed = what
        rule = Rule(kind, found.condition, words, found.called, found.always, found.hours, after)
        return self._later(rule, deed)

    def _later(self, rule: Rule, deed: Deed | None) -> Later:
        if deed is None:
            return Later(rule)
        if deed.leave is Leave.REFUSED:
            raise CannotDo(instant.NOT_ALLOWED)
        rule = replace(rule, text=self._in_full(rule.text, deed), deed=deed.what)
        if deed.leave is Leave.GIVEN:
            return Later(rule)
        asks_then = rule.repeats or rule.waits_for_something or deed.sort in _ASKED_THEN
        return Later(rule, leave=Leave.GIVEN if asks_then else Leave.ASK, asks_then=asks_then)

    def _in_full(self, text: str, deed: Deed) -> str:
        """The same wish in words that say all: 「消して」 alone means something else tomorrow."""
        whole = verbs.please(deed.what)
        if deed.looks or whole == deed.what:
            return text
        try:
            again = self._hands.grasp(whole)
        except CannotDo:
            return text
        return whole if again and again.what == deed.what else text

    def _what(self, rest: str) -> tuple[Kind, str, Deed | None] | None:
        """What is to be done then; None if it is nothing that JARVIS is told to do."""
        rest = rest.strip("、")
        if _TWO.search(rest):
            return None
        if _JUST_TELL.fullmatch(rest):
            return Kind.REMINDER, "", None
        if _LINKED.search(rest) and (said := _TOLD.fullmatch(rest) or _REMINDER.fullmatch(rest)):
            return Kind.REMINDER, _reminds_of(said["what"], rest), None
        if deed := self._hands.grasp(rest):
            return Kind.TASK, rest, deed
        if not _WANTS.search(rest):
            return None
        asks = _ASKS.search(rest) or _INFORMATION.search(rest)
        knows = self._hands.concerns(rest) or router.job_for(rest) is not Job.TALK or asks
        said = None if knows else _TOLD.fullmatch(rest)
        if said and len(said["what"]) <= _LONGEST_NAME and not _NO_NAME.search(said["what"]):
            # 「7時に薬を教えて」
            return Kind.REMINDER, said["what"], None
        return (
            (Kind.TASK, rest, None) if (knows or _ANSWERS.search(rest)) and not _MORE.search(rest) else None
        )

    def _of_what_comes(self, rest: str, when: Time, now: datetime) -> tuple[Kind, str, Deed | None] | None:
        """「(明日の7時に) ゴミの日だから教えて」"""
        parts = reasons.split(rest.strip("、"))
        if parts is None or not _JUST_TELL.fullmatch(parts[1]):
            return None
        today = when.at.date() if isinstance(when, Once) else None
        return Kind.REMINDER, events.read(parts[0], now).told(today, later=True), None

    def _for_a_while(self, text: str, now: datetime) -> Later | None:
        """Something is done now, and the opposite of it later."""
        until = _UNTIL.sub("に、", text)
        if until != text:
            found = self._find(until, now)
            if found is None:
                return None
            time, rest = found.time, found.without(until)
        elif long := _FOR.search(text):
            seconds = lasts(long.groupdict())
            time, rest = Once(now + timedelta(seconds=seconds), seconds), _without(text, long.span(), "")
        else:
            return None
        deed = self._hands.grasp(rest)
        if deed is None or deed.looks or not isinstance(time, Once):
            return None
        pairs = ((done.match(deed.what), by) for done, by in _ENDED_BY)
        ends = next((f"{found['name']}{by}" for found, by in pairs if found), "")
        if not ends or (
            deed.what.endswith("にする") and "消音" not in deed.what and not _TURNS_ON.search(rest)
        ):
            return None
        end = self._hands.grasp(ends)
        if end is None or end.looks or end.what == deed.what or end.leave is not Leave.GIVEN:
            return None
        return Later(Rule(Kind.TASK, time, ends, deed=end.what), deed, deed.leave)

    def _before_a_plan(self, text: str, now: datetime) -> Later | None:
        """「会議の10分前に教えて」"""
        found = _A_PLAN.fullmatch(text)
        if not found or re.search(r"(?:時|分|半|日の出|日の入り?|日没)$", found["what"].rstrip("の")):
            return None
        what, seconds = found["what"], lasts(found.groupdict())
        if (plans := self._plans()) is None:
            if _PLANS.search(what):
                raise CannotDo(NO_IPAD)
            return None
        tomorrow = now.date() + timedelta(days=1)
        about = re.sub(r"^(?:私の|僕の|俺の|次の|今度の|今日の|明日の)+", "", what)
        ahead = [
            plan
            for plan in plans
            if plan.begins > now
            and not plan.whole_day
            and (about in plan.title or _ANY_PLAN.fullmatch(what))
            and ("明日" not in what or plan.begins.date() == tomorrow)
        ]
        if not ahead:
            if _PLANS.search(what):
                raise CannotDo(f"「{about}」という予定は、見つかりません。")
            return None
        at = ahead[0].begins - timedelta(seconds=seconds)
        if at <= now:
            raise CannotDo(f"{ahead[0].title}は、もうすぐ始まります。")
        return Later(Rule(Kind.REMINDER, Once(at), f"{length(seconds)}後に、{ahead[0].title}です。"))


def _check_the_first(rule: Rule, day: str, now: datetime) -> None:
    """Nothing here begins later than the next time."""
    due, first = rule.next(now), times.find(f"{day}の夜に", now)
    begins = first.time.at.date() if first and not first.begin and isinstance(first.time, Once) else None
    if due and (begins is None or due.date() < begins):
        raise CannotDo(
            f"いつから始めるかは、決められません。次は{days.called(due.date(), now.date())}になります。"
        )


def _without(text: str, span: tuple[int, int], gap: str = "|") -> str:
    return text[: span[0]] + gap + text[span[1] :]


def _name(left: str) -> str | None:
    """The name of a timer: what is left when all else is taken away. None if that is no name."""
    pieces = _KNOWN.sub("|", left).split("|")
    names = []
    for count, piece in enumerate(pieces):
        name = _BEHIND_A_NAME.sub("", _BEFORE_A_NAME.sub("", piece) if count else _GREETING.sub("", piece))
        if name:
            names.append(name)
    if not names:
        return ""
    name = names[0]
    return name if len(names) == 1 and len(name) <= _LONGEST_NAME and not _NO_NAME.search(name) else None


_GREETING = re.compile(
    r"^(?:私を|僕を|俺を|自分を|じゃあ|まず|次に|次は|新しく|新しい|ちょっと|今から|いまから|これから|あと|もう|一応|念のため|ごめん|、)+"
)


def _reminds_of(what: str, said: str) -> str:
    """What a reminder is about. What the user wants to hear word for word ends with a full stop."""
    what = what.strip('「」『』"、')
    if verbs.is_verb(what):
        return what
    if "忘れ" in said[len(what) :]:
        return f"{what}を忘れないでください。"
    return f"{what}。" if _LITERALLY.search(said) else what
