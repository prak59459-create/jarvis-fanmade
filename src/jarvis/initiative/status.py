"""Answers what JARVIS is doing, what has become of something, and whether everything is all right."""

import re
import time
from collections.abc import Awaitable, Callable, Sequence

from ..core.cloud import PROVIDERS
from ..core.events import Outcome
from ..core.hands import Deed, Done, Tool
from ..core.tasks import Task, TaskStatus
from ..core.text import beginning
from ..memory.history import Past
from ..routines.times import length

# What was asked for longer ago is not what somebody means by 「さっき」.
_LATELY = 12 * 3600.0
_MOST_TOLD = 3

_POLITE = r"(?:ください|下さい|くれる|くれますか|もらえる|もらえますか|ね|よ)*"
_IS = r"(?:の|ん|です|ますか|か|だ|かな|っけ|なの|ところ)*"
_NOW = re.compile(
    rf"(?:今|いま|現在)?(?:は|って|、)*(?:何|なに)(?:か|を)?(?:して|やって|動いて|進めて|調べて|考えて)(?:い)?(?:る|ます){_IS}"
    # 「仕事を教えて」 may be about anybody's.
    rf"|(?:(?:今|いま|現在)の?(?:作業|仕事|タスク)|作業|タスク)(?:状況|の状況|の一覧|一覧)?(?:は|って|を)?(?:何|なに|どう|ある|あります|中|教えて|見せて)?(?:なって(?:い)?る)?{_IS}{_POLITE}"
)
_WHICH = (
    r"(?:(?:さっき|先ほど|この前|今|いま|最後に?)の?)?(?:(?:頼ん|お願いし|聞い|調べ)(?:た|だ|て(?:い|)た|てもらって(?:い|)た|でた)(?:の|こと|やつ|件|もの|話)?"
    r"|(?:件|やつ|話|作業|仕事|タスク|質問)|(?:調べ物|調べもの|調査|依頼|頼み(?:ごと|事)?|検索))"
)
_BECOME = re.compile(
    rf"{_WHICH}(?:は|って|、|の)*(?:(?:もう|まだ)?(?:どうなっ(?:た|て(?:い)?る|ています)|どうです|どう|終わっ(?:た|て(?:い)?る)|終わりました|できた|できました|済んだ|進んで(?:い)?る"
    rf"|結果(?:は|を)?(?:教えて)?|わかった|分かった|見つかった|まだ)){_IS}{_POLITE}"
    rf"|(?:進み具合|進捗|進行状況|経過)(?:は|って|を)?(?:どう|教えて|どうなって(?:い)?る)?{_IS}{_POLITE}"
)
_STILL = re.compile(
    rf"(?:まだ|もう)(?:終わら|でき|わから|分から)ない{_IS}|まだ(?:かかる|かかりそう|です)?{_IS}|あとどれ(?:くらい|ぐらい){_IS}"
    rf"|(?:結果|答え)(?:は|って)?(?:まだ|どう|出た)?{_IS}"
)
_REPORT = re.compile(
    rf"(?:今の|現在の|いまの)?(?:状況|現状|ステータス)(?:を)?(?:報告|確認|は|って|を?教えて|どう(?:なって(?:い)?る)?)?(?:して)?{_IS}{_POLITE}"
    r"|(?:何|なに)か(?:変わった|気になる|気づいた|気付いた|おかしな?い?|注意する|報告する?|伝える?|知らせ(?:る|たい)?)?(?:こと|点|ところ|問題|異常|報告|お知らせ|連絡)(?:は|が|って)?"
    rf"(?:ある|あった|ない|なかった|あります|ありました|ありません|ありますか)?{_IS}"
    rf"|(?:全部|すべて|みんな|家も?パソコンも?)?(?:異常|問題)(?:は|が)?(?:ない|ありません|なし){_IS}"
)


class Status:
    """A part of the gateway that only tells (see `gateway.Part`)."""

    own = True
    can: Sequence[str] = ()
    cannot: Sequence[str] = ()

    def __init__(
        self,
        active: Callable[[], Sequence[Task]],
        past: Callable[[], Sequence[Past]],
        report: Callable[[str], Awaitable[str]],
    ) -> None:
        """`active`: what goes on just now; `past`: what an expert was asked for, the newest first;
        `report`: how everything is, with this said about the work."""
        self._active = active
        self._past = past
        self._report = report

    def grasp(self, text: str) -> Deed | None:
        asked = re.sub(r"[\s。、.,?？!！]", "", text)
        # Before this is a task itself
        work = self._active()
        if _NOW.fullmatch(asked):
            return _tell(doing(work) or "今は手が空いています。ご用件をどうぞ。")
        if _BECOME.fullmatch(asked) or (work and _STILL.fullmatch(asked)):
            return _tell(doing(work, still=True)) if work else self._what_came_of_it()
        if _REPORT.fullmatch(asked):
            said = doing(work)

            async def do() -> Done:
                return Done(await self._report(said))

            # Some of it may be the title of a plan.
            return Deed("状況を報告する", do, looks=True, outside=True)
        return None

    def _what_came_of_it(self) -> Deed | None:
        last = next(iter(self._past()), None)
        if last is None or time.time() - last.ended > _LATELY:
            return None
        what, ago = f"「{last.asked}」", length(60 * max(1, round((time.time() - last.ended) / 60)))
        match last.outcome:
            case Outcome.DONE:
                said = f"{what}は、{ago}前に終わりました。{beginning(last.answer)}"
            case Outcome.FAILED:
                said = f"{what}は、{ago}前に調べましたが、うまくいきませんでした。もう一度、頼んでください。"
            case _:
                said = f"{what}は、{ago}前に、途中で止めました。"
        return _tell(said, outside=True)

    def concerns(self, text: str) -> bool:
        return False

    def tools(self) -> Sequence[Tool]:
        return ()

    def surroundings(self) -> str:
        return ""


def doing(work: Sequence[Task], *, still: bool = False) -> str:
    """「「…」を、Gemini が調べています。始めてから40秒です。」"""
    told = []
    for task in work[:_MOST_TOLD]:
        who = _who(task.who)
        if task.status is TaskStatus.QUEUED:
            does = "順番を待っています"
        else:
            does = "調べています" if task.searching else "実行しています" if task.acting else "考えています"
        since = length(max(1, round(time.perf_counter() - task.created)))
        told.append(
            f"「{task.title}」を、{who}{'まだ' if still else ''}{does}。始めてから{since}です。"
            if task.status is not TaskStatus.QUEUED
            else f"「{task.title}」は、{does}。"
        )
    if (more := len(work) - _MOST_TOLD) > 0:
        told.append(f"ほかに{more}件あります。")
    return "".join(told)


def _who(names: str) -> str:
    """Who works on it, as it is said; nothing if it is the model on this computer alone."""
    spoken = {provider.name: provider.spoken for provider in PROVIDERS.values()}
    those = [spoken.get(name, "手元のモデル") for name in names.split("、") if name]
    return f"{'と'.join(those)}が" if any(name in spoken for name in names.split("、")) else ""


def _tell(said: str, *, outside: bool = False) -> Deed:
    async def do() -> Done:
        return Done(said)

    return Deed("今していることを答える", do, looks=True, outside=outside)
