"""What is to be done later, as one of the things that JARVIS has its hands on."""

import re
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from .. import days, reasons
from ..core.hands import CannotDo, Deed, Done, Leave, Tool
from ..core.text import fold
from . import conditions, events, talk, times
from .conditions import World
from .rules import Kind, Rule, Rules
from .times import DURATION, Every, NoSuchTime, Once, lasts, length
from .words import ALARM, PLEASE, Asks, Later, Reader

# So long JARVIS waits for the answer to a question of its own, and for 「毎回」 after a rule.
_WAITS = timedelta(seconds=60)
_LONGEST_ANSWER = 20
# So many are read aloud, and so many the expert gets to read.
_MOST_SAID = 5
_MOST_LISTED = 20

_PLEASE = r"(?:して|お願い(?:します)?|ください|頼む|教えて|やって|いい|良い|ね|よ|です|が)*"
_EVERY_TIME = re.compile(rf"(?:毎回|いつも|毎度|ずっと|何度でも)(?:で|に|は|も)?{_PLEASE}")
_ONLY_ONCE = re.compile(rf"(?:一度|一回|1度|1回|今回)だけ(?:で|に)?{_PLEASE}")

# How those are called that there are

_KINDS = {
    Kind.TIMER: r"タイマー",
    Kind.ALARM: ALARM,
    Kind.REMINDER: r"リマインダー?|リマインド|お知らせ|通知",
}
_ANY_KIND = r"予約|ルール|自動化(?:ルール)?|オートメーション"
_THING = rf"(?P<thing>{'|'.join((*_KINDS.values(), _ANY_KIND))})"
_RINGS = rf"(?P<thing>タイマー|{ALARM})"
_WHICH = r"(?P<which>.*?)"
_ENDS = r"(?:ください|下さい|くれる|くれますか|もらえる|ます|ですか|です|だっけ|っけ|かな|か|の|ね|よ)*"
_ALL = r"全部|ぜんぶ|すべて|全て|みんな|両方|ふたつとも|二つとも"
_IS_THERE = re.compile(
    # Not 「タイマーって何」
    rf"(?!.*(?:って|とは)(?:何|なに)(?:ですか|なの|だっけ|か)?$){_WHICH}{_THING}(?:の|は|って|を|が|に|も|、|今|一覧|リスト|全部|すべて|全て|状況|中身|内容)*"
    r"(?:何(?:分|時|個|件|が)?|なに|どんなの|どれ|いくつ|いつ)?(?:に|が|か)?"
    r"(?:ある|あり|あった|入ってる|入っている|入って|かかってる|かかっている|動いてる|動いている|残ってる|残っている|鳴る|鳴り|教えて|見せて"
    rf"|確認して|確認|言って|出して|読んで|読み上げて|知りたい|どうなってる|どうなっている)?{_ENDS}"
)
_LEFT = re.compile(
    rf"(?:{_WHICH}{_RINGS}(?:は|の|って|が|まで|、)*)?(?:残り|あと)(?:の)?(?:時間)?(?:は|って|、)*"
    r"(?:ど(?:れ|の)(?:くらい|ぐらい)|何分|何秒|何時間|いくつ|時間)?(?:くらい|ぐらい)?(?:で)?"
    rf"(?:を)?(?:残ってる|残っている|ある|鳴る|終わる|な|教えて|見せて|知りたい)?{_ENDS}"
)
_AWAY = re.compile(
    rf"(?:やっぱり?|もう|じゃあ|、)*{_WHICH}{_THING}(?:を|は|も|、)*(?P<all>{_ALL})?(?:を|、|もう)*"
    r"(?:(?:消し|けし|止め|とめ|やめ|切っ|外し|なくし|(?:キャンセル|取り?消し?|取りやめ|解除|削除|停止|中止|終了|オフに?|なしに|無しに)(?:し)?)(?:て|とい?て)?"
    r"|いらない|要らない|いりません|不要|なしで?|無しで?|鳴らさない(?:で)?|鳴らさなくて(?:も)?(?:いい|大丈夫)?|しないで)"
    rf"(?:{PLEASE}|です)"
)
_CHANGED = re.compile(
    rf"{_WHICH}{_THING}(?:の)?(?:時間|時刻)?(?:を|は|、)*(?P<to>.+?)(?:に|へ)?"
    rf"(?P<how>変え|変更し?|ずらし|(?:し|設定し|セットし)?直し|し)(?:て|とい?て){PLEASE}"
)
_MOVED = re.compile(
    rf"(?:{_WHICH}{_RINGS})?(?:を|に|は|、)*(?:あと|もう|さらに)*{DURATION}(?:だけ|ほど|くらい|ぐらい)?(?:、)?"
    r"(?:(?:延ばし|伸ばし|のばし|延長し?|長くし|増やし|追加し?|足し|プラスし?|遅らせ|遅くし)|(?P<less>短くし|減らし|早め|早くし|縮め))"
    rf"(?:て|とい?て){PLEASE}"
)
_BEFORE_WHICH = re.compile(
    r"^(?:今の|いまの|今|私の|僕の|俺の|(?:登録|セット|設定|予約)し(?:た|てある|てる|ている)|(?:かけ|入れ)(?:た|てる|てある)|入ってる|頼んだ|頼んでた|の|、)+"
)
_BEHIND_WHICH = re.compile(r"(?:の|、|を|です|でお願い|って|という|っていう)+$")
_NEWEST = re.compile(
    r"(?:最後|さっき|最新|一番新しい|いちばん新しい|今さっき|先ほど)(?:の|に(?:作っ|頼ん|セットし)た)*"
)
_FIRST = re.compile(r"(?:最初|次|一番早い|いちばん早い)")
_DAY = re.compile(rf"{days.WORD}|{days.WEEKDAY}|{days.DATE}|今夜|今晩|明朝|明晩")

_ABOUT_LATER = re.compile(
    rf"(?:タイマー|{ALARM}|リマインド|リマインダー).*|起こして|(?:予約|自動化)(?:を|し)|(?:(?:分|時間|秒|日|週間)後に|(?:分|時間|秒)間?だけ).+[てで]{PLEASE}$"
    r"|(?:毎(?:日|朝|晩|週|月|時)|ごとに|たびに|たら|[時分半]に|(?:前|前日|前の日|当日)の?(?:朝|昼|夜|晩)?に)"
    r".*(?:教え|知らせ|言っ|伝え|起こし|つけ|消し|閉め|開け|流し|止め|開い|閉じ|まとめ|読ん|鳴らし|かけ|(?:よう|こと)に(?:し|頼ん))"
    rf"[てで]{PLEASE}$"
)


class Routines:
    """Keeps what is to be done later, and understands what is said about it (see `gateway.Part`)."""

    own = True
    can: Sequence[str] = ("タイマー、アラーム、お知らせ", "時刻や条件を決めた予約")
    cannot: Sequence[str] = ()

    def __init__(
        self,
        rules: Rules,
        reader: Reader,
        world: World,
        *,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.rules = rules
        self._reader = reader
        self._world = world
        self._now = now
        # What is said next may be the answer to something.
        self._answers: Callable[[str], Deed | None] | None = None
        self._until = datetime.min
        # While it reads, the other hands are asked what they make of a text, and not this one.
        self._busy = False

    def grasp(self, text: str) -> Deed | None:
        if self._busy:
            return None
        now, answers = self._now(), self._answers
        self._answers = None
        with self._reading():
            if answers and now < self._until and len(text) <= _LONGEST_ANSWER:
                try:
                    if deed := answers(text):
                        return deed
                except CannotDo:
                    # It was no answer.
                    pass
            return (
                self._of_what_there_is(times.tidy(text), now)
                or self._new(text, now)
                or self._for_a_reason(text, now)
            )

    def concerns(self, text: str) -> bool:
        return not self._busy and bool(_ABOUT_LATER.search(times.tidy(text)))

    @contextmanager
    def _reading(self) -> Iterator[None]:
        self._busy = True
        try:
            yield
        finally:
            self._busy = False

    def _wait_for(self, answers: Callable[[str], Deed | None]) -> None:
        self._answers, self._until = answers, self._now() + _WAITS

    def _ask(self, question: str, answers: Callable[[str], Deed | None]) -> Deed:
        async def do() -> Done:
            self._wait_for(answers)
            return Done(question)

        return Deed("予約について聞く", do, looks=True)

    # Something new

    def _new(self, text: str, now: datetime) -> Deed | None:
        found = self._reader.read(text, now)
        if isinstance(found, Asks):
            again = found.again
            return self._ask(found.question, lambda answer: self._new(again(times.tidy(answer)), self._now()))
        return self._make(found, now) if found else None

    def _make(self, later: Later, now: datetime) -> Deed:
        """Setting it is a deed as well: it is written down, and can be taken back."""
        rule, first = later.rule, later.first
        promise = talk.promise(rule, now)

        async def do() -> Done:
            done = await first.do() if first else None
            # 「3分」 counts from now, even if the user had to be asked first.
            made = self.add(replace(rule, agreed=later.leave is Leave.ASK), self._now())
            said = f"{done.said if done else ''}{promise}"
            if later.asks_then:
                said += "そのときに、してもよいか確認します。"
            if rule.waits_for_something:
                said += self._already(rule)
                self._wait_for(lambda answer: self._how_often(made.id, answer))
            return Done(said, self._taken_back(made, done.undo if done else None))

        question = f"{promise}よろしいですか。"
        if first:
            question = f"{first.question or f'「{first.what}」をしてもよろしいですか。'}{promise}"
        sort = first.sort if first else ""
        return Deed(talk.setting(rule, now), do, sort, later.leave, question)

    def every(self, when: Every, text: str) -> Deed | None:
        """What lets JARVIS do this by itself from now on. None if it does so already, or can't."""
        with self._reading():
            later = self._reader.timed(when, text)
        if later is None or any(rule.repeats and rule.deed == later.rule.deed for rule in self.rules.all):
            return None
        return self._make(later, self._now())

    def add(self, rule: Rule, now: datetime) -> Rule:
        """Keeps it, and works out when it is due."""
        if isinstance(rule.when, Once) and rule.when.after:
            rule = replace(rule, when=Once(now + timedelta(seconds=rule.when.after), rule.when.after))
        return self.rules.add(replace(rule, due=rule.next(now), made=now))

    def cancel(self, id: int) -> Deed | None:
        """What takes this one away."""
        rule = self.rules.get(id)
        return self._cancel([rule], self._now()) if rule else None

    def pause(self, id: int, now: bool) -> None:
        """It stays, and nothing comes of it until it goes on."""
        if rule := self.rules.get(id):
            self.rules.put(replace(rule, active=not now, due=None if now else rule.next(self._now())))

    def _taken_back(self, rule: Rule, first: Deed | None) -> Deed:
        async def do() -> Done:
            self.rules.drop(rule.id)
            if first:
                await first.do()
            return Done("取り消しました。")

        return Deed("予約を取り消す", do)

    def _already(self, rule: Rule) -> str:
        """If it is so already, it is the next time that counts."""
        condition = rule.condition
        if (
            condition is None
            or condition.lasting
            or isinstance(condition, conditions.Crosses | conditions.Begins)
        ):
            return ""
        return "今はもうそうなっているので、次からです。" if condition.those(self._world, frozenset()) else ""

    def _how_often(self, id: int, answer: str) -> Deed | None:
        """「毎回」 after a rule that was meant for once, and 「一度だけ」 after one that was not."""
        rule, said = self.rules.get(id), times.tidy(answer)
        if rule is None:
            return None
        if _EVERY_TIME.fullmatch(said):
            return self._put(rule, replace(rule, always=True), "毎回にする", "はい、毎回そうします。")
        if _ONLY_ONCE.fullmatch(said):
            return self._put(rule, replace(rule, always=False), "一度だけにする", "はい、一度だけにします。")
        return None

    # What there is already

    def _for_a_reason(self, text: str, now: datetime) -> Deed | None:
        """「明日は休みだから、アラームを止めて」"""
        parts = reasons.split(times.tidy(text))
        if parts is None:
            return None
        return self._of_what_there_is(events.read(parts[0], now).place(parts[1]), now)

    def _of_what_there_is(self, text: str, now: datetime) -> Deed | None:
        for pattern, does in (
            (_LEFT, self._tell_what_is_left),
            (_IS_THERE, self._tell_what_there_is),
            (_AWAY, self._put_away),
            (_MOVED, self._move),
            (_CHANGED, self._change),
        ):
            if (found := pattern.fullmatch(text)) and (deed := does(found, now)):
                return deed
        return None

    def _tell_what_is_left(self, found: re.Match[str], now: datetime) -> Deed | None:
        thing = found["thing"]
        those = self._those(found["which"] or "", _kinds(thing or "タイマー"), now)
        if not those:
            # 「あと何分」 may be about something else.
            return _say(f"{thing}は、ありません。") if thing and those is not None else None
        return _say(talk.left(those[:_MOST_SAID], now))

    def _tell_what_there_is(self, found: re.Match[str], now: datetime) -> Deed | None:
        thing, which = found["thing"], found["which"]
        kinds = _kinds(thing) if _of_one_kind(thing) else tuple(Kind)
        those = self._those(which, kinds, now)
        if those is None:
            return None
        of_others = thing in _OF_OTHERS and (bool(which) or thing != "予約")
        if not those and (of_others or found.end("thing") == len(found.string)):
            # 「タイマー」 alone wants one, and 「レストランの予約」 is not ours.
            return None
        return _say(talk.told(those, now, thing))

    def _put_away(self, found: re.Match[str], now: datetime) -> Deed | None:
        thing, which = found["thing"], found["which"]
        those = self._those(which, _kinds(thing), now)
        if those is None or (not those and thing in _OF_OTHERS):
            return None
        if not those:
            return _say(f"{f'{_bare(which)}の' if _bare(which) else ''}{thing}は、ありません。")
        if len(those) == 1 or found["all"] or re.fullmatch(_ALL, _bare(which)):
            return (
                self._leave_out(those[0], now)
                if self._is_for_one_day(those, which)
                else self._cancel(those, now)
            )
        names = "、".join(talk.called(rule, now) for rule in those[:_MOST_SAID])

        def choose(answer: str) -> Deed | None:
            chosen = self._those(times.tidy(answer), _kinds(thing), self._now())
            several = chosen and len(chosen) > 1 and not re.fullmatch(_ALL, _bare(times.tidy(answer)))
            return None if not chosen or several else self._cancel(chosen, self._now())

        return self._ask(f"{len(those)}件あります。{names}です。どれを取り消しますか。", choose)

    def _is_for_one_day(self, those: Sequence[Rule], which: str) -> bool:
        """「明日のアラームは鳴らさないで」: the day after it rings again."""
        return len(those) == 1 and those[0].repeats and bool(_DAY.fullmatch(_bare(which)))

    def _leave_out(self, rule: Rule, now: datetime) -> Deed:
        due = rule.next(rule.due or now)
        said = f"{talk.called(rule, now, this_time=True)}は、お休みにします。"
        if due:
            said += f"次は、{days.called(due.date(), now.date())}の{days.clock(due)}です。"
        return self._put(rule, replace(rule, due=due), "一度休む", said)

    def _cancel(self, those: Sequence[Rule], now: datetime) -> Deed:
        names = [talk.called(rule, now) for rule in those]

        async def back() -> Done:
            for rule in those:
                self.rules.add(rule)
            return Done("元に戻しました。")

        async def do() -> Done:
            for rule in those:
                self.rules.drop(rule.id)
            said = f"{names[0]}を取り消しました。" if len(those) == 1 else f"{len(those)}件を取り消しました。"
            return Done(said, Deed("予約を元に戻す", back))

        return Deed(f"{'、'.join(names[:_MOST_SAID])}を取り消す", do)

    def _move(self, found: re.Match[str], now: datetime) -> Deed | None:
        """「タイマーを3分延ばして」"""
        thing = found["thing"]
        those = self._those(found["which"] or "", _kinds(thing or "タイマー"), now)
        if not those:
            return _say(f"{thing}は、ありません。") if thing and those is not None else None
        rule, seconds = those[0], lasts(found.groupdict()) * (-1 if found["less"] else 1)
        assert rule.due
        due = rule.due + timedelta(seconds=seconds)
        if due <= now:
            raise CannotDo("それだと、もう時間が過ぎてしまいます。")
        when = rule.when
        if isinstance(when, Once):
            when = Once(due, max(0.0, when.after + seconds) if when.after else 0.0)
        moved = replace(rule, when=when, due=due)
        said = (
            talk.left([moved], now)
            if rule.kind is Kind.TIMER
            else f"{days.called(due.date(), now.date())}の{days.clock(due)}にしました。"
        )
        return self._put(rule, moved, f"{length(abs(seconds))}{'早める' if seconds < 0 else '延ばす'}", said)

    def _change(self, found: re.Match[str], now: datetime) -> Deed | None:
        """「明日のアラームを8時に変えて」"""
        thing, which, how = found["thing"], found["which"], found["how"]
        those = [
            rule for rule in self._those(which, _kinds(thing), now) or () if not rule.waits_for_something
        ]
        if how == "し" and not (those and _bare(which)):
            # 「アラームを7時にして」 makes one.
            return None
        if not those:
            return _say(f"{thing}は、ありません。")
        rule = those[0]
        if long := re.fullmatch(DURATION, found["to"]):
            seconds = lasts(long.groupdict())
            changed = replace(rule, when=Once(now + timedelta(seconds=seconds), seconds))
        else:
            to = self._another_time(rule, found["to"], now)
            if to is None or to.vague or to.begin:
                return None
            when = to.time
            if isinstance(rule.when, Every) and isinstance(when, Once):
                when = replace(rule.when, hour=when.at.hour, minute=when.at.minute)
            changed = replace(rule, when=when)
        changed = replace(changed, due=changed.next(now))
        return self._put(rule, changed, "時刻を変える", f"{talk.when(changed, now)}に変えました。")

    def _another_time(self, rule: Rule, to: str, now: datetime) -> times.Found | None:
        """「10時」 is one of the day on which it was to be, if that is possible."""
        wakes = rule.kind is Kind.ALARM
        if isinstance(rule.when, Once) and not _DAY.search(to):
            at = rule.when.at
            try:
                return times.find(f"{at.month}月{at.day}日の{to}に", now, wakes=wakes)
            except NoSuchTime:
                pass
        try:
            return times.find(f"{to}に", now, wakes=wakes)
        except NoSuchTime as why:
            raise CannotDo(str(why)) from why

    def _put(self, before: Rule, after: Rule, what: str, said: str) -> Deed:
        async def back() -> Done:
            self.rules.put(before)
            return Done("元に戻しました。")

        async def do() -> Done:
            self.rules.put(after)
            return Done(said, Deed("予約を元に戻す", back))

        return Deed(f"{talk.called(before, self._now())}を、{what}", do)

    def _those(self, which: str, kinds: Collection[Kind], now: datetime) -> list[Rule] | None:
        """The ones that are meant; None if it is not about any of them."""
        rules, which = [rule for rule in self.rules.all if rule.kind in kinds], _bare(which)
        if not which or re.fullmatch(_ALL, which):
            return rules
        if _NEWEST.fullmatch(which):
            return [max(rules, key=lambda rule: rule.made)] if rules else []
        if _FIRST.fullmatch(which):
            return rules[:1]
        if long := re.fullmatch(DURATION, which):
            seconds = lasts(long.groupdict())
            return [rule for rule in rules if seconds in (rule.length, rule.after)]
        named = fold(which)
        found = [rule for rule in rules if _is_called(rule, named)]
        return found or self._at_that_time(which, rules, now)

    def _at_that_time(self, which: str, rules: list[Rule], now: datetime) -> list[Rule] | None:
        try:
            found = times.find(f"{which}に", now, wakes=True)
        except NoSuchTime:
            return None
        if found is None or found.begin or found.end < len(which):
            return None
        if isinstance(found.time, Every):
            weekdays = found.time.weekdays
            return [rule for rule in rules if isinstance(rule.when, Every) and rule.when.weekdays == weekdays]
        if not isinstance(found.time, Once):
            return None
        at = found.time.at
        due = [(rule, rule.due) for rule in rules if rule.due]
        if found.vague:
            return [rule for rule, then in due if then.date() == at.date()]
        exactly = [rule for rule, then in due if then == at]
        if exactly or _DAY.search(which):
            return exactly
        return [rule for rule, then in due if (then.hour % 12, then.minute) == (at.hour % 12, at.minute)]

    # For the expert

    def surroundings(self) -> str:
        now, rules = self._now(), self.rules.all
        if not rules:
            return ""
        lines = [f"{rule.id}: {talk.called(rule, now)}" for rule in rules[:_MOST_LISTED]]
        return "予約（番号: 内容）:\n" + "\n".join(lines)

    def tools(self) -> Sequence[Tool]:
        return (
            Tool(
                "schedule",
                "後でするように予約する。時刻になったとき、または条件のとおりになったときに、知らせる、アラームを鳴らす、または頼まれたことをする。"
                "予約したことは、そのときになってからするので、それに使う道具は今は呼び出さない。",
                self._schedule,
                {
                    "when": {
                        "type": "string",
                        "description": "いつするか。「10分後」「明日の7時」「平日の7時半」「30分ごと」「日の入りの10分前」"
                        "「玄関のドアが開いたら」「室温が28度を超えたら」「Steamを開いたら」のように書く。",
                    },
                    "kind": {
                        "type": "string",
                        "enum": ["tell", "alarm", "do"],
                        "description": "tell は text を知らせる。alarm はアラームを鳴らす。do は text をそのときにする。",
                    },
                    "text": {
                        "type": "string",
                        "description": "tell では「薬を飲む」のような用件。do では「リビングの照明を消して」のような、頼む言い方の一文。",
                    },
                    "always": {
                        "type": "boolean",
                        "description": "条件のとおりになるたびに、毎回するなら true。",
                    },
                },
                ("when", "kind", "text"),
            ),
            Tool(
                "unschedule",
                "予約を取り消す。",
                self._unschedule,
                {"number": {"type": "integer", "description": "「予約」の一覧にある番号。"}},
                ("number",),
            ),
        )

    async def _schedule(self, filled_in: Mapping[str, Any]) -> Deed | str:
        when, kind, text = (str(filled_in.get(key) or "").strip() for key in ("when", "kind", "text"))
        kinds = {"tell": Kind.REMINDER, "alarm": Kind.ALARM, "do": Kind.TASK}
        if kind not in kinds or not when or (kind != "alarm" and not text):
            return "when、kind（tell、alarm、do のどれか）、text を書いてください。"
        now = self._now()
        with self._reading():
            later = self._reader.planned(when, kinds[kind], text, filled_in.get("always") is True, now)
        return self._make(later, now)

    async def _unschedule(self, filled_in: Mapping[str, Any]) -> Deed | str:
        number = str(filled_in.get("number", ""))
        deed = self.cancel(int(number)) if number.isdecimal() else None
        return deed or f"{number} 番の予約は、ありません。"


# What these words stand for besides, JARVIS knows nothing of.
_OF_OTHERS = ("お知らせ", "通知", "予約", "ルール")


def _of_one_kind(thing: str) -> bool:
    return any(re.fullmatch(pattern, thing) for pattern in _KINDS.values())


def _kinds(thing: str) -> Collection[Kind]:
    of_one = [kind for kind, pattern in _KINDS.items() if re.fullmatch(pattern, thing)]
    return of_one or [kind for kind in Kind if kind is not Kind.TIMER]


def _bare(which: str) -> str:
    return _BEHIND_WHICH.sub("", _BEFORE_WHICH.sub("", which))


def _is_called(rule: Rule, named: str) -> bool:
    own = [fold(text) for text in (rule.text, rule.deed, rule.called) if text]
    # One Chinese character is a name: 「薬」
    return (len(named) > 1 or named > "ヿ") and any(named in text or text in named for text in own)


def _say(text: str) -> Deed:
    async def do() -> Done:
        return Done(text)

    return Deed("予約を確認する", do, looks=True)
