"""The name JARVIS is called by, in all the ways the speech recogniser writes it down."""

import re
import unicodedata
from typing import NamedTuple

NAME = "ジャービス"

_EXACT = r"ジャー?[ビヴ]ィ?ス|ジャーヴィス|jarvis"
# A short, foreign name is easily taken for something that only sounds like it. None of these is a word,
# and none of them comes up in eleven hours of television and read sentences. 「サービス」 does.
_ALIKE = (
    r"(?:(?<![ァ-ヶー])|(?<=ヘイ))(?:ジャ|じゃ|チャ|ちゃ|シャ|キャ|ジョ|じょ|ザ)[ーァアあ]*"
    r"(?:ビ|び|ヴィ?|ピ|リ)[ィイ]?[ッっ]?(?:ス|す|ズ|シュ)(?![トムク])"
)
_SPOKEN = rf"(?:{_EXACT}|{_ALIKE})(?:さん)?"
_HEY = r"(?:ねえ|ねぇ|おい|ヘイ|へい|hey|ok)"
# What becomes of 「ねえ」 and 「ヘイ」 right in front of the name.
_LIKE_HEY = r"(?:(?:[ネメレデニヒヘケ]|[シチイ]ェ|ニュ)[イーリ]?|い?えい|え|へえ)"
_BREAK = r"[、,。.!?\s]"
# 「ジャービスの声」 is about JARVIS, 「ジャービス、今何時」 is meant for it. The recogniser writes no commas.
_ABOUT = r"(?:[のはがをにと]|も(?!う)|って|みたい|じゃな)"

_CALL = re.compile(rf"(?:{_SPOKEN})(?:{_BREAK}+|(?!{_ABOUT}))", re.I)
_IN_FRONT = re.compile(rf"^(?:{_HEY}|{_LIKE_HEY})?{_BREAK}*(?:{_SPOKEN})(?:{_BREAK}+|(?!{_ABOUT}))", re.I)
_AT_THE_END = re.compile(rf"(?<![のはがをにとも])(?:(?:{_BREAK}|{_HEY})*(?:{_SPOKEN}))+{_BREAK}*$", re.I)
# The recogniser expects the name, and has made 「メジャービス」 of 「メジャーデビュー」. These words go on like that.
# At the beginning of a sentence it is 「ねえ、ジャービス」.
_IN_A_WORD = re.compile(r"(?:[^ァ-ヶー][ドメレロ]|ソル|マネー?|[セデベレ]ン)$")
_REST_OF_A_WORD = re.compile(r"[ァ-ヶー]*")
# 「ジャービス、今日の天気は」 is taken for 「ジャービス卿の天気は」.
_TODAY = re.compile(r"^(?:卿|京|教|きょう)(?=[のはも])")
# With silence around it, this is no service that anybody talks about.
_ALONE = re.compile(rf"{_HEY}?{_BREAK}*サービス{_BREAK}*", re.I)


class Call(NamedTuple):
    # Where in the text it ends.
    end: int
    # It may be nothing but a part of another word.
    doubtful: bool


def request(text: str, *, certain: bool = False) -> str | None:
    """What JARVIS is asked by somebody who calls it by its name.

    NAME if they said nothing else, and None if they did not call it. If it
    has to be certain, what may be a part of another word is no call.
    """
    text = unicodedata.normalize("NFKC", text).strip()
    if _ALONE.fullmatch(text):
        return NAME
    call = last_call(text)
    if not call or (certain and call.doubtful):
        return None
    return _TODAY.sub("今日", text[call.end :].strip()) or without(text).strip() or NAME


def last_call(text: str, *, cut: bool = False) -> Call | None:
    """The last time somebody calls JARVIS in the text. It is only doubtful if all of them are.

    `cut` means that the text may begin in the middle of a word that sounds like the name.
    """
    found: Call | None = None
    end = 0
    for spoken in _CALL.finditer(text):
        before = text[end : spoken.start()]
        doubtful = bool(_IN_A_WORD.search(before) or (cut and not end and _REST_OF_A_WORD.fullmatch(before)))
        end = spoken.end()
        if not doubtful or not found or found.doubtful:
            found = Call(end, doubtful)
    return found


def without(text: str) -> str:
    """The utterance without the name it was addressed to, in front or at the end."""
    text = _IN_FRONT.sub("", text)
    return _AT_THE_END.sub("", text)


def is_called(text: str) -> bool:
    """Whether the name comes up at all."""
    return re.search(_SPOKEN, unicodedata.normalize("NFKC", text), re.I) is not None
