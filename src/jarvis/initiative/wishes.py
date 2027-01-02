"""Understands what the user says about being spoken to, and what they ask about how things are."""

import re
from collections.abc import Sequence
from datetime import datetime, timedelta

from .. import days
from ..core.hands import Deed, Done, Tool
from ..routines import times
from ..routines.times import DURATION, lasts, length
from .initiative import Initiative
from .status import Status

_USUALLY = timedelta(hours=2)
# For good, or until the user says otherwise
ALWAYS = datetime.max

_PLEASE = r"(?:ください|下さい|くれる|くれますか|ほしい|欲しい|もらえる|ね|よ|って)*"
_THAT = r"(?:それ|これ|今の|[そこ](?:の|んな)(?:話|こと|件|お知らせ|提案|通知)|そういうの)(?:は|について(?:は)?|なら|も)?"
_NO_MORE = r"(?:もう|二度と|今後)*(?:は)?"
_NEVER = re.compile(
    rf"(?:{_THAT})?{_NO_MORE}(?:言わ|知らせ|お知らせし|教え|伝え|話さ|提案し|通知し)"
    rf"(?:ないで{_PLEASE}|なくて(?:も)?(?:いい|大丈夫|結構)(?:です|よ|から)*)"
    # 「もういい」 alone only ends what JARVIS is saying.
    rf"|(?:{_THAT})?{_NO_MORE}(?:いらない|要らない|不要)(?:です|よ|から)*|{_THAT}{_NO_MORE}(?:いい|結構|十分)(?:です|よ|から)*"
)
_TALK = r"(?:話し?かけ|声(?:を)?かけ|しゃべりかけ|喋りかけ)"
_HUSH = re.compile(
    rf"(?:(?P<today>今日(?:一日)?|明日まで|今夜|今晩)|{DURATION}|しばらく|少し|ちょっと|今|いま|(?P<always>もう|ずっと|二度と|今後|これから))?"
    r"(?:の?(?:間|あいだ))?(?:は|だけ)*(?:集中(?:し(?:たい|て(?:い)?る)|する)(?:から|ので|んだ)*)?"
    r"(?P<by_itself>(?:そっち|そちら|自分)(?:の?(?:ほう|方))?から(?:は)?|勝手に)?"
    rf"(?:{_TALK}|邪魔し|(?P<offers>提案(?:は|を)?し|おせっかい(?:は|を)?し))"
    rf"(?:ないで{_PLEASE}|ないように(?:して)?{_PLEASE}|なくて(?:も)?いい(?:です|よ)*)"
)
_SPEAK = re.compile(
    rf"(?:もう|また|これからは?|いつでも)*(?:(?:自分|そっち|そちら)から)?(?:{_TALK}|提案し)て(?:も)?(?:いい|大丈夫|かまわない|構わない|オーケー|ok)(?:です|だ|よ|ね|から)*"
    rf"|(?:また|(?:自分|そっち|そちら)から)+(?:{_TALK}|提案し)て{_PLEASE}",
    re.IGNORECASE,
)


class Wishes:
    """A part of the gateway (see `gateway.Part`). It has no tools: nobody but the user decides about this."""

    own = True
    can: Sequence[str] = ()
    cannot: Sequence[str] = ()

    def __init__(self, initiative: Initiative, status: Status) -> None:
        self._initiative = initiative
        self._status = status

    def grasp(self, text: str) -> Deed | None:
        said = times.tidy(text).replace("、", "")
        number = self._initiative.told_just_now
        if number is not None and _NEVER.fullmatch(said):
            return self._tell_no_more(number)
        if _SPEAK.fullmatch(said):
            return self._speak_again()
        if found := _HUSH.fullmatch(said):
            return self._keep_quiet(found)
        return self._status.grasp(text)

    def _tell_no_more(self, number: int) -> Deed:
        told = self._initiative.told

        async def back() -> Done:
            told.answered(number, "")
            return Done("はい。またお知らせします。")

        async def do() -> Done:
            told.answered(number, "never")
            return Done("わかりました。これについては、もう言いません。", Deed("またお知らせする", back))

        return Deed("これについては、もう知らせない", do)

    def _speak_again(self) -> Deed:
        async def do() -> Done:
            self._initiative.hush(None)
            return Done("はい。気づいたことがあれば、お伝えします。")

        return Deed("自分から話しかける", do)

    def _keep_quiet(self, found: re.Match[str]) -> Deed:
        now, again = self._initiative.now(), ""
        if found["always"] or found["by_itself"] or found["offers"]:
            until, when = ALWAYS, "これからは"
            again = "「話しかけていいよ」と言えば、元に戻ります。"
        elif found["today"]:
            morning = now.replace(
                hour=max(1, self._initiative.config.quiet_to), minute=0, second=0, microsecond=0
            )
            until = morning if morning > now else morning + timedelta(days=1)
            when = f"{days.called(until.date(), now.date())}の{days.clock(until)}まで"
        else:
            seconds = lasts(found.groupdict()) or _USUALLY.total_seconds()
            until, when = now + timedelta(seconds=seconds), f"{length(seconds)}は"

        async def do() -> Done:
            self._initiative.hush(until)
            return Done(f"わかりました。{when}、こちらからは話しかけません。{again}", self._speak_again())

        return Deed("自分からは話しかけない", do)

    def concerns(self, text: str) -> bool:
        return False

    def tools(self) -> Sequence[Tool]:
        return ()

    def surroundings(self) -> str:
        return ""
