"""Cuts a streamed answer into sentences, and turns written text into text to read aloud."""

import re
import unicodedata
from dataclasses import dataclass, field

_END = re.compile(r"[。！？!?]+|\n")
_OPEN, _CLOSE = "「『（(", "」』）)"
_LONGEST = 120

_FENCE = "```"

# Told to say the conclusion first, some models write the word in front of it.
_LABEL = re.compile(r"\A[\s*]*(?:結論|答え|回答)[\s*]*[:：][\s*]*")


def without_label(answer: str) -> str:
    return _LABEL.sub("", answer)


def fold(text: str) -> str:
    """One spelling for all: no spaces and quotes, small letters, and Hiragana for Katakana."""
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"[\s・_'’\"“”「」『』【】]+", "", text)
    return text.translate(_HIRAGANA)


_HIRAGANA = {code: code - 0x60 for code in range(ord("ァ"), ord("ヶ") + 1)}


@dataclass(frozen=True)
class Segment:
    text: str
    code: bool = False
    # Whether it stood at the beginning of a line.
    new_line: bool = field(default=True, compare=False)


class SentenceSplitter:
    """Takes an answer in pieces and gives back whole sentences as soon as they are complete.

    Code between ``` lines comes out line by line, marked as code.
    """

    def __init__(self) -> None:
        self._rest = ""
        self._in_code = False
        self._begun = False
        self._new_line = True

    def feed(self, piece: str) -> list[Segment]:
        self._rest += piece
        return self._take()

    def flush(self) -> list[Segment]:
        done = self._take()
        rest, self._rest = self._rest, ""
        if self._in_code:
            if not rest.strip().startswith(_FENCE) and rest.strip():
                done.append(Segment(rest, code=True))
        elif not rest.strip().startswith(_FENCE):
            done += self._sentence(rest)
        self._in_code = False
        return done

    def _take(self) -> list[Segment]:
        done: list[Segment] = []
        while True:
            if self._in_code or self._rest.lstrip().startswith(_FENCE):
                line, newline, after = self._rest.partition("\n")
                if self._in_code or line.strip():
                    if not newline:
                        return done
                    self._rest = after
                    if line.strip().startswith(_FENCE):
                        self._in_code = not self._in_code
                        self._new_line = True
                    else:
                        done.append(Segment(line, code=True))
                else:
                    self._rest = after
                continue
            cut = self._sentence_end()
            if cut is None:
                return done
            sentence, self._rest = self._rest[:cut], self._rest[cut:]
            done += self._sentence(sentence)

    def _sentence(self, piece: str) -> list[Segment]:
        text = piece.strip() if self._begun else without_label(piece).strip()
        ends_line = piece.endswith("\n")
        if not text:
            self._new_line = self._new_line or ends_line
            return []
        self._begun = True
        new_line, self._new_line = self._new_line, ends_line
        return [Segment(text, new_line=new_line)]

    def _sentence_end(self) -> int | None:
        text = self._rest
        for end in _END.finditer(text):
            before = text[: end.end()]
            depth = sum(before.count(c) for c in _OPEN) - sum(before.count(c) for c in _CLOSE)
            # A full stop inside 「…」 belongs to the quotation. A bracket that is still open at the end
            # of the line was never meant to be closed.
            if depth <= 0 or end.group() == "\n":
                return end.end()
        if len(text) > _LONGEST:
            cut = max(text.rfind(c, 0, _LONGEST) for c in "、，, ")
            return cut + 1 if cut > 0 else _LONGEST
        return None


class BracketFilter:
    """Takes notes in brackets out of an answer, even when they arrive in several pieces."""

    _LONGEST = 60

    def __init__(self, note: re.Pattern[str], brackets: str) -> None:
        self._note = note
        self._open, self._close = brackets[0], brackets[1]
        self._held = ""

    def without(self, piece: str) -> str:
        """What can be passed on by now."""
        text = self._note.sub("", self._held + piece)
        at = text.rfind(self._open)
        if at < 0 or self._close in text[at:] or len(text) - at > self._LONGEST:
            self._held = ""
            return text
        self._held = text[at:]
        return text[:at]

    def rest(self) -> str:
        """What was held back until the end but was no such note."""
        rest, self._held = self._held, ""
        return rest


def cut(text: str) -> list[Segment]:
    """A text that is there in full, as sentences."""
    splitter = SentenceSplitter()
    return [*splitter.feed(text), *splitter.flush()]


def beginning(answer: str, longest: int = 200) -> str:
    """So much of an answer as somebody may want to hear once more: whole sentences, and no code."""
    said = ""
    for segment in cut(answer):
        text = "" if segment.code else speakable(segment.text)
        if said and len(said) + len(text) > longest:
            break
        said += text
    return said


def gap(before: str, text: str, *, new_line: bool) -> str:
    """What belongs between two sentences that are shown one after the other."""
    if not before:
        return ""
    # Japanese needs no space between them.
    latin = before[-1].isascii() and text[:1].isascii()
    return "\n" if new_line else " " if latin else ""


_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_URL = re.compile(r"https?://[^\s、。）)」]+")
_LINE_MARK = re.compile(r"^\s*(?:#{1,6}\s+|[-*+•・]\s+|>\s*)")
_MARKS = re.compile(r"\*\*|__|\*|`|~~")
_RULE = re.compile(r"^[\s\-=*_|:]+$")
_EMOJI = re.compile("[\U0001f000-\U0001faff\u2600-\u27bf\ufe0f\u200d]")


def speakable(text: str) -> str:
    """The sentence without Markdown, web addresses and emoji; empty if nothing is left to say."""
    text = _LINK.sub(r"\1", text)
    text = _URL.sub("リンク", text)
    text = _LINE_MARK.sub("", text)
    if _RULE.match(text):
        return ""
    text = _MARKS.sub("", text).replace("|", "、")
    text = _EMOJI.sub("", text)
    return text.strip() if re.search(r"\w", text) else ""
