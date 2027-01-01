"""What somebody says whom JARVIS has called: that it can stop, or that it should call again later."""

import re
from collections.abc import Callable

from ..core import instant
from ..core.calls import LATER, Reaction, Tone
from ..core.instant import Action
from . import times
from .times import DURATION, lasts, length
from .words import ALARM, PLEASE

_LONGEST = 24 * 3600.0

_IT = rf"(?:(?:その|この)?(?:タイマー|{ALARM}|お知らせ|通知|音|ベル|それ|これ)(?:の音)?(?:を|は|、)*)?(?:もう|今すぐ|すぐ)?"
_OFF = re.compile(
    rf"{_IT}(?:止め|とめ|消し|けし|切っ|やめ|解除し|(?:オフ|ストップ|終わり|おしまい|静か)(?:に)?し|黙っ)(?:て|とい?て){PLEASE}"
    rf"|{_IT}(?:オフ|ストップ|終わり|おしまい|もういい|いい|大丈夫|いらない|オッケー|ok)(?:で(?:いい)?|に)?(?:です|だ|よ|ね|から)*",
    re.IGNORECASE,
)
_SEEN = re.compile(
    r"(?:はい|うん|ああ|あー|おー|、)*(?:わかっ(?:た|てる)|分かっ(?:た|てる)|わかりました|分かりました|了解|りょうかい|オーケー|オッケー|ok|はーい|はい)"
    r"(?:よ|です|って|、)*(?:ありがと(?:う)?(?:ございます|ね)?)?",
    re.IGNORECASE,
)
_THANKS = re.compile(r"(?:どうも)?ありがと(?:う)?(?:ございます|ね)?|サンキュー|助かった(?:よ)?")
_UP = re.compile(
    r"(?:もう|うん|はい|今|、)*(?:起き(?:た|てる|ている|てます|ています|ました|ます|るよ?)|おきた(?:よ)?|目が覚め(?:た|ました))"
    r"(?:よ|から|って|ってば|、)*(?:止めて|もういい|大丈夫)?"
)
# 「飲んだよ」 after 「薬を飲む時間です。」
_DONE = re.compile(
    r"(?:もう|さっき|今|はい|、)*[^、。]{0,5}?(?:った|んだ|いた|いだ|した|きた|けた|めた|せた|れた|てた|てる|ました)(?:よ|ね|から|って)*"
)
_AFTER = re.compile(
    rf"(?:うーん|ごめん|ちょっと|あと|もう|後|さらに|じゃあ|ん|、)*{DURATION}(?:だけ|くらい|ぐらい|ほど|間|後|あと|したら|経ったら|たったら|待って|寝かせて|寝させて)*"
    r"(?:に|で|、)*(?:もう(?:一度|一回|1回|1度)|また|再度)?(?:、)?"
    rf"(?:(?:寝かせ|寝させ|待っ|延ばし|伸ばし|のばし|延長し|教え|知らせ|お知らせし|鳴らし|起こし|言っ|声(?:を)?かけ|休ませ|お願いし|スヌーズし)(?:て|とい?て){PLEASE}"
    r"|寝る|寝たい|延長|スヌーズ|お願い(?:します)?|ください)?(?:ね|よ|な)*"
)
_A_LITTLE = re.compile(
    r"(?:うーん|ごめん|、)*(?:スヌーズ(?:し?て)?|(?:あと|もう)(?:ちょっと|ちょい|少し|すこし)(?:だけ|待って|寝かせて|寝させて|寝たい|寝る|、)*"
    r"|まだ(?:眠い|ねむい|寝る|寝たい|寝かせて|寝てたい|早い|起きない|起きたくない)|眠い|ねむい|二度寝(?:する|したい)?"
    r"|(?:また|、)*(?:あと|後|のち)(?:ほど)?(?:で|に(?:して)?)(?:また|もう(?:一度|一回)|、)*(?:教えて|知らせて|言って|鳴らして|お願い|やる|する|飲む|行く)?"
    r"|もう(?:一度|一回)?(?:後で|あとで)(?:教えて|知らせて|言って)?|今(?:は)?(?:ちょっと)?(?:無理|むり|忙しい|手が離せない|できない|だめ))"
    rf"(?:です|なので|から|{PLEASE})"
)


def hears(tone: Tone, text: str) -> Callable[[str], Reaction | None]:
    """How what is said is taken while JARVIS calls. `text` is what it calls for."""

    def hear(said: str) -> Reaction | None:
        if tone is Tone.ALARM and instant.is_murmur(said):
            # Whoever is half asleep mumbles, and then sleeps on.
            return Reaction(goes_on=True)
        bare = times.tidy(said).strip("。、.,!?！？ ")
        found = instant.match(said)
        if found and found.action is Action.REPEAT:
            return Reaction(text)
        if (found and found.action is Action.STOP) or _OFF.fullmatch(bare) or _SEEN.fullmatch(bare):
            return Reaction()
        if _THANKS.fullmatch(bare):
            return Reaction("どういたしまして。")
        if _UP.fullmatch(bare):
            return Reaction("おはようございます。" if tone is Tone.ALARM else "")
        if (after := _AFTER.fullmatch(bare)) and (seconds := lasts(after.groupdict())):
            return _later(tone, min(seconds, _LONGEST))
        if _A_LITTLE.fullmatch(bare):
            return _later(tone, LATER[tone])
        return Reaction() if tone is Tone.NOTE and _DONE.fullmatch(bare) else None

    return hear


def _later(tone: Tone, seconds: float) -> Reaction:
    does = "お知らせします" if tone is Tone.NOTE else "鳴らします"
    return Reaction(f"{length(seconds)}後に、もう一度{does}。", seconds)
