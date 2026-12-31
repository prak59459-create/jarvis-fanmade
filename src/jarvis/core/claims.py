"""Notices when the expert says that something is done, and has not done it.

Now and then a model answers 「暖房をつけました」 without ever having asked for
the tool that does it. Nobody can tell from the words alone, so whatever sounds
like that waits until it is known.
"""

import re

_END = re.compile(r"[。！？!?]+[」』）)]*|\n")

# What somebody does to a thing. 「し」 stands for all that ends in 「する」.
_DOES = (
    r"し|いたし|致し|つけ|付け|点け|灯し|切り|開け|開き|閉め|閉じ|止め|下げ|上げ|変え|入れ|かけ|流し|移し|送り|作り|書き|暖め|温め|整え|切り替え"
    r"|始め|落とし|立ち上げ|直し|増やし|減らし|加え|外し|片付け|まとめ|覚え|空け|鳴らし|並べ|取り消し|進め|確かめ|調べ"
)
_CLAIM = re.compile(
    rf"(?:{_DOES})(?:ておき|てい?き|てみ)?ま(?P<past>した|す)(?:ので|から|ね|よ)?[。．.!！\s」』）)]*$"
)
# The same endings, and nothing is done.
_ONLY_WORDS = re.compile(
    r"(?:承知|了解|かしこまり|失礼|お待たせ|安心|お?勧め|お?すすめ|オススメ|推測|推奨|影響|意味|存在|お答え|お応え|説明|案内|紹介|感謝|提案"
    r"|想定|予想|関係|お話|お伝え|心配|期待|理解|共感|お察し|到着|発生|変化|増減|安定|一致|適|待機|お待ち|応援|同意|お断り|遠慮)(?:いた)?(?:し|致し)?ま"
)

_REQUEST = re.compile(
    r"[てで](?:くれ|もら|ほし|欲し|くださ|下さ|ちょうだい|頂戴|おいて|ね)|お願い|頼む|頼み|といて|たいん?"
)
_QUESTION = re.compile(
    r"[?？]\s*$|(?:です|ます|でした|ました|ません|た|る|い|ん|の)(?:か|かな|かね)[。\s]*$|っけ[。\s]*$"
    r"|何(?!か)|なに(?!か)|どう(?!にか|しても)|どこ(?!か)|いつ(?!も|か)|誰(?!か)|だれ(?!か)|どれ|どっち|どちら|どの|いくつ|いくら|なぜ|なんで"
)


def wants_a_deed(wish: str) -> bool:
    """Whether something is to be done, so that an answer alone is not enough."""
    return bool(_REQUEST.search(wish)) or not _QUESTION.search(wish)


def is_claim(sentence: str) -> bool:
    """Whether it says that something was done, or is being done."""
    return bool(_CLAIM.search(sentence)) and not _ONLY_WORDS.search(sentence)


def is_past(sentence: str) -> bool:
    claim = _CLAIM.search(sentence)
    return claim is not None and claim["past"] == "した"


class Doubt:
    """Lets an answer through as it comes, sentence by sentence, up to the first that is a claim."""

    def __init__(self) -> None:
        # From the first claim on nothing is let through.
        self.claims = False
        self._kept: list[str] = []
        self._begun = ""

    def through(self, piece: str) -> str:
        """What can be said for sure by now."""
        self._begun += piece
        sure = ""
        while end := _END.search(self._begun):
            sentence, self._begun = self._begun[: end.end()], self._begun[end.end() :]
            sure += self._judged(sentence)
        return sure

    def rest(self) -> str:
        """The same for what is left at the end of the answer."""
        sentence, self._begun = self._begun, ""
        return self._judged(sentence)

    def announced(self) -> str:
        """What was kept back, now that something is really done. What sounds as if it were over by then is left out."""
        return "".join(sentence for sentence in self._kept if not is_past(sentence))

    def _judged(self, sentence: str) -> str:
        self.claims = self.claims or is_claim(sentence)
        if self.claims:
            self._kept.append(sentence)
            return ""
        return sentence
