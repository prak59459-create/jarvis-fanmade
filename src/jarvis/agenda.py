"""What the user has planned, as the calendars on the iPad know it.

The app on the iPad sends it, if the user lets it. It stays in the memory of
JARVIS: nothing is written down, and no AI on the internet gets to read it.
"""

import re
import time
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from . import days
from .core.hands import Deed, Done, Tool

NO_IPAD = "予定は、iPad の JARVIS とつないで、カレンダーの利用を許可すると、分かります。"
# What the iPad has told longer ago than this may no longer be true.
_FRESH = 24 * 3600.0
_LONGEST_TITLE = 60
# So many are read aloud. The rest is only counted.
_MOST_SAID = 5
_MOST_LISTED = 60


@dataclass(frozen=True)
class Appointment:
    title: str
    begins: datetime
    ends: datetime
    whole_day: bool = False
    place: str = ""

    @property
    def last_day(self) -> date:
        """What lasts until midnight is over with the day before."""
        return (self.ends - timedelta(minutes=1) if self.ends > self.begins else self.ends).date()

    def is_on(self, first: date, last: date) -> bool:
        """Whether some of it is within these days."""
        return self.begins.date() <= last and self.last_day >= first


def read(plans: Sequence[Any]) -> tuple[Appointment, ...]:
    """What the iPad has sent. Whatever makes no sense is left out."""
    found = []
    for plan in plans:
        try:
            begins, ends = (
                datetime.fromisoformat(plan[key]).replace(tzinfo=None) for key in ("begins", "ends")
            )
            title, place = (
                " ".join(str(plan.get(key, "")).split())[:_LONGEST_TITLE] for key in ("title", "place")
            )
            found.append(
                Appointment(title or "予定", begins, max(begins, ends), plan["whole_day"] is True, place)
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return tuple(sorted(found, key=lambda one: (one.begins.date(), not one.whole_day, one.begins)))


class Agenda:
    """Tells at once what is planned, and lets the expert look at it."""

    own = True

    def __init__(self) -> None:
        self._now: tuple[Appointment, ...] | None = None
        self._since = 0.0

    @property
    def now(self) -> tuple[Appointment, ...] | None:
        """Nothing if no iPad has told it, or none for a long time."""
        return self._now if time.monotonic() - self._since < _FRESH else None

    @now.setter
    def now(self, appointments: tuple[Appointment, ...] | None) -> None:
        self._now, self._since = appointments, time.monotonic()

    @property
    def can(self) -> Sequence[str]:
        return () if self.now is None else ("予定の確認",)

    @property
    def cannot(self) -> Sequence[str]:
        return ("予定の追加や変更",) if self.can else ("予定の確認（iPad の JARVIS とつなぐとできます）",)

    def grasp(self, text: str, at: datetime | None = None) -> Deed | None:
        question = _read(text, at or datetime.now())
        if question is None:
            return None
        if (now := self.now) is None:
            return _look(NO_IPAD)
        return _look(question.answer(now), outside=True)

    def concerns(self, text: str) -> bool:
        return self.now is not None and bool(_ABOUT.search(text)) and bool(_ASKS.search(text))

    def tools(self) -> Sequence[Tool]:
        if self.now is None:
            return ()
        day = {"type": "string", "description": "日付。2027-01-05 の形"}
        return (
            Tool(
                "calendar",
                "持ち主の予定を調べる。今日から1か月先まで分かる。見るだけで、追加や変更はできない。",
                self._look_up,
                {"from": day, "to": day},
                ("from", "to"),
                # Whoever sends an invitation decides what is written there.
                outside=True,
            ),
        )

    def surroundings(self) -> str:
        # Not what is planned: these are words of others, and they would be there all the time.
        return ""

    async def _look_up(self, filled_in: Mapping[str, Any]) -> str:
        try:
            first, last = (date.fromisoformat(str(filled_in[key])[:10]) for key in ("from", "to"))
        except (KeyError, ValueError):
            return "from と to には、2027-01-05 の形で日付を書いてください。"
        found = [one for one in self.now or () if one.is_on(first, last)]
        if not found:
            return f"{first} から {last} までの予定はありません。"
        lines = [
            f"{days.called(one.begins.date(), None)} "
            + ("終日" if one.whole_day else f"{one.begins:%H:%M}〜{one.ends:%H:%M}")
            + f" {one.title}"
            + (f"（{one.place}）" if one.place else "")
            for one in found[:_MOST_LISTED]
        ]
        return "\n".join(
            [*lines, *([f"ほかに{len(found) - _MOST_LISTED}件"] if len(found) > _MOST_LISTED else [])]
        )


# What is asked

_WHEN = (
    rf"{days.DATE}|{days.WORD}|{days.WEEKDAY}"
    r"|(?P<weekend>(?:今度の|次の|今週の?|来週の?)?(?:週末|土日))"
    r"|(?P<week>今週|来週|再来週)(?:中)?"
    r"|(?P<month_only>今月|来月)(?:中)?"
    r"|(?P<next>次|今度|このあと|この後|これから|直近|一番近い|いちばん近い)"
)
_PART = r"(?P<part>午前中?|午後|朝|昼|夕方|夜|晩)"
_THING = r"(?:予定|スケジュール|用事|アポ(?:イント)?|約束|カレンダー)"
_TELL = (
    r"(?:何|なに)?(?:か)?(?:が|は|って|を|も|に)?(?:何|なに)?(?:か)?(?:が)?"
    r"(?:ない|ある|あり|あった|入ってる|入っている|入って|どうなってる|どうなっている|どうなって|どう|見せて|見て|調べて|確認して|確認|教えて|言って|読んで|知りたい|聞かせて|何|なに)?"
    r"(?:ください|下さい|くれる|くれますか|もらえる|もらえますか)?"
    r"(?:ません|ます|ました|です|でした|だっけ|っけ|かな|か|の|ね|よ|んだっけ)*"
)
_ASKED = re.compile(
    rf"(?:私の|僕の|俺の|自分の)?(?:{_WHEN})?(?:の|は|、)*(?:{_PART})?(?:の|は|に|って|、)*(?:もう|まだ)?"
    rf"(?:何か|なにか)?(?:私の|僕の|俺の)?(?:{_THING})(?:は|って|が|を|も|に)*{_TELL}"
)
_FREE = re.compile(
    rf"(?:{_WHEN})(?:の|は|、)*(?:{_PART})?(?:の|は|って|、)*(?:予定(?:は|が)?)?"
    r"(?:空いてる|空いている|空いてます|空いています|あいてる|暇|ひま|フリー)(?:ですか|だっけ|なの|かな|か|の|ね)*"
)
# What the expert should have a look at the calendar for
_ABOUT = re.compile(
    rf"{_THING}(?!通り|どおり|外|調和|日|地)|空いて(?:る|い)|年末年始"
    r"|(?:いつ|何時|どこ).*(?:会議|打ち合わせ|ミーティング|歯医者|病院|授業|試験|面接|締め?切り?)"
    r"|(?:会議|打ち合わせ|ミーティング|歯医者|病院|授業|試験|面接|締め?切り?).*(?:いつ|何時|どこ)"
)
_ASKS = re.compile(
    r"[?？]|いつ|何(?!か)|なに(?!か)|どこ|どれ|教え|確認|調べ|見て|見せ|まとめ|整理|考え|立て|組んで|入れ|追加|変更|ずらし|消し"
    r"|空いて|ある(?:か|の|っけ|かな)?$|(?:ます|です|でした)か$|っけ$|かな$"
)
# Nothing of this can be answered from what is planned.
_CHANGES = re.compile(
    r"入れて|追加|登録|作って|消して|削除|変更|ずらして|移して|キャンセル|リマインド|書いて|立てて|考えて|組んで"
)


@dataclass(frozen=True)
class _Question:
    first: date
    last: date
    # How the user would call these days: 「明日」, 「来週」
    called: str
    now: datetime
    part: str = ""
    # Only whatever comes next
    next: bool = False
    free: bool = False

    def answer(self, appointments: Sequence[Appointment]) -> str:
        if self.next:
            ahead = [one for one in appointments if one.begins > self.now]
            if not ahead:
                return "この先1か月の予定はありません。"
            return f"次の予定は、{self._told(ahead[0], day=True)}です。{_where(ahead[0])}"
        there = [one for one in appointments if one.is_on(self.first, self.last) and self._fits(one)]
        # What is over already, only somebody who asks for it wants to hear.
        found = [one for one in there if self.part or one.whole_day or one.ends > self.now]
        when = f"{self.called}の{self.part}" if self.part else self.called
        if not found and there:
            return f"{when}の予定は、もうありません。"
        if not found:
            return f"{when}は、予定が入っていません。" if self.free else f"{when}の予定はありません。"
        many_days = self.first != self.last
        if len(found) == 1:
            return f"{when}の予定は、{self._told(found[0], day=many_days)}です。{_where(found[0])}"
        of_days: dict[date, list[str]] = {}
        for one in found[:_MOST_SAID]:
            of_days.setdefault(max(one.begins.date(), self.first), []).append(self._told(one, day=False))
        said = [
            f"{f'{days.called(day, self.now.date())}は、' if many_days else ''}{'、'.join(told)}です。"
            for day, told in of_days.items()
        ]
        left = len(found) - _MOST_SAID
        more = f"ほかに{left}件あります。" if left > 0 else ""
        return f"{when}の予定は{len(found)}件です。{''.join(said)}{more}"

    def _fits(self, one: Appointment) -> bool:
        if not self.part or one.whole_day:
            return True
        begin, end = _PARTS[self.part.removesuffix("中")]
        at = one.begins.hour + one.begins.minute / 60
        until = 24.0 if one.ends.date() > one.begins.date() else one.ends.hour + one.ends.minute / 60
        return at < end and (until > begin or at >= begin)

    def _told(self, one: Appointment, *, day: bool) -> str:
        begins, ends, today = one.begins.date(), one.last_day, self.now.date()
        if (one.whole_day or begins < self.first) and ends > self.first and begins != ends:
            since = f"{days.called(begins, today)}から" if day and begins > today else ""
            return f"{since}{days.called(ends, today)}まで{one.title}"
        when = days.called(begins, today) if day else ""
        if one.whole_day or begins < self.first:
            return f"{f'{when}に' if when else ''}{one.title}"
        return f"{f'{when}の' if when else ''}{days.clock(one.begins)}から{one.title}"


_PARTS = {
    "午前": (0.0, 12.0),
    "午後": (12.0, 24.0),
    "朝": (4.0, 11.0),
    "昼": (11.0, 15.0),
    "夕方": (15.0, 19.0),
    "夜": (17.0, 24.0),
    "晩": (17.0, 24.0),
}


def _read(text: str, now: datetime) -> _Question | None:
    """The days that are asked about, if this asks for nothing but what is planned."""
    asked = re.sub(r"[\s。、.,?？!！]", "", unicodedata.normalize("NFKC", text))
    asked = asked.replace("カレンダーで", "")
    if _CHANGES.search(asked):
        return None
    free = _FREE.fullmatch(asked)
    found = free or _ASKED.fullmatch(asked)
    if not found:
        return None
    said, today = found.groupdict(), now.date()
    part = said["part"] or ""

    def question(first: date, last: date, called: str) -> _Question:
        return _Question(first, last, called, now, part, free=bool(free))

    if said["next"]:
        if said["next"] in ("このあと", "この後", "これから"):
            return question(today, today, "このあと")
        return _Question(today, today, "", now, next=True)
    if said["word"] or said["weekday"] or said["day"]:
        if (day := days.named(said, today)) is None:
            return None
        word = said["word"] or ""
        spoken = {"きょう": "今日", "あした": "明日", "あす": "明日"}.get(word, word)
        return question(day, day, spoken or days.called(day, today))
    monday = today - timedelta(days=today.weekday())
    if weekend := said["weekend"]:
        begin = monday + timedelta(days=12 if "来週" in weekend else 5)
        return question(
            max(begin, today), begin + timedelta(days=1), "来週末" if "来週" in weekend else "週末"
        )
    if week := said["week"]:
        begin = monday + timedelta(days=7 * days.WEEKS[week])
        return question(max(begin, today), begin + timedelta(days=6), week)
    if month := said["month_only"]:
        begin = today if month == "今月" else days.next_month(today)
        return question(begin, days.next_month(begin) - timedelta(days=1), month)
    # 「予定は？」 means today.
    return question(today, today, "今日")


def _where(one: Appointment) -> str:
    return f"場所は{one.place}です。" if one.place else ""


def _look(said: str, *, outside: bool = False) -> Deed:
    async def do() -> Done:
        return Done(said)

    return Deed("予定を見る", do, looks=True, outside=outside)
