"""The name JARVIS is called by, in all the ways the speech recogniser writes it down."""

import re
import unicodedata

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
_BREAK = r"[、,。.!?\s]"
# 「ジャービスの声」 is about JARVIS, 「ジャービス、今何時」 is meant for it. The recogniser writes no commas.
_ABOUT = r"(?:[のはがをにと]|も(?!う)|って|みたい|じゃな)"

_CALL = re.compile(rf"(?:{_SPOKEN})(?:{_BREAK}+|(?!{_ABOUT}))", re.I)
_IN_FRONT = re.compile(rf"^{_HEY}?{_BREAK}*(?:{_SPOKEN})(?:{_BREAK}+|(?!{_ABOUT}))", re.I)
_AT_THE_END = re.compile(rf"(?<![のはがをにとも])(?:{_BREAK}|{_HEY})*(?:{_SPOKEN}){_BREAK}*$", re.I)
# The recogniser expects the name, so 「メジャーデビュー」 may become 「メジャービス」. It writes the same for
# 「ねえ、ジャービス」, but there nothing comes before it.
_IN_A_WORD = re.compile(r"[^ァ-ヶー](?!(?:ヘイ|ハイ|オーケー|オッケー)$)[ァ-ヶー]+$")
# With silence around it, this is no service that anybody talks about.
_ALONE = re.compile(rf"{_HEY}?{_BREAK}*サービス{_BREAK}*", re.I)


def request(text: str) -> str | None:
    """What JARVIS is asked by somebody who calls it by its name.

    NAME if they said nothing else, and None if they did not call it.
    """
    text = unicodedata.normalize("NFKC", text).strip()
    if _ALONE.fullmatch(text):
        return NAME
    end = called_until(text)
    return None if end is None else text[end:].strip() or without(text).strip() or NAME


def called_until(text: str) -> int | None:
    """Where in the text the last call by the name ends; None if there is none."""
    calls = list(_CALL.finditer(text))
    return calls[-1].end() if calls else None


def is_doubtful(text: str) -> bool:
    """Whether the last call may be nothing but a part of another word in the middle of a sentence."""
    calls = list(_CALL.finditer(text))
    return bool(calls) and _IN_A_WORD.search(text[: calls[-1].start()]) is not None


def without(text: str) -> str:
    """The utterance without the name it was addressed to, in front or at the end."""
    text = _IN_FRONT.sub("", text)
    return _AT_THE_END.sub("", text)


def is_called(text: str) -> bool:
    """Whether the name comes up at all."""
    return re.search(_SPOKEN, unicodedata.normalize("NFKC", text), re.I) is not None
