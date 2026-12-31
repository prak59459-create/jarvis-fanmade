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

# To look at something, to find something out, or to tell it. Once that was looked at, it is no mere claim.
_LOOKED = re.compile(
    r"(?:確認|検索|調査|チェック|把握|拝見|分析|要約|比較|計測|測定|読み取り|読み込み|リストアップ)(?:いた)?し(?:てみ|ておき)?ま"
    r"|(?:調べ|確かめ|見つけ|見|読み|読み取り|探し)(?:てみ|ておき|てき)?ま"
)

_REQUEST = re.compile(
    r"[てで](?:くれ|もら|ほし|欲し|くださ|下さ|ちょうだい|頂戴|おいて|ね)|お願い|頼む|頼み|といて|たいん?"
)
# 「メモを読んで、決まったことを教えて」 wants no more than an answer.
_TO_LOOK = re.compile(
    r"(?:読ん|読み上げ|教え|調べ|見|見せ|のぞい|覗い|確認し|確かめ|チェックし|要約し|説明し|解説し|比べ|比較し|探し|さがし|検索し|聞かせ"
    r"|言っ|答え|考え|数え|計算し|分析し|(?:内容|要点|ポイント|結果|こと)を(?:短く|簡単に)?まとめ)"
    r"[てで](?:みて|きて|おいて|くれ(?:る|ます|ない|ません)?か?|もらえ(?:る|ます|ない|ません)?か?|ください|下さい|ほしい|欲しい|[ねよ])*"
)
_LEFT = re.compile(rf"[てで][、。\s]*(?:$|[^\w])|{_REQUEST.pattern}")
# To be told later takes something to be set.
_LATER = re.compile(
    r"\d\s*(?:秒|分|時間|日|週間)後|[\d一二三四五六七八九十]\s*時(?:半|\s*\d+\s*分)?(?:に|頃|ごろ)|[っい]たら|毎[朝晩夕日週月年]|平日|アラーム|タイマー|リマイン"
)
_QUESTION = re.compile(
    r"[?？]\s*$|(?:です|ます|でした|ました|ません|た|る|い|ん|の)(?:か|かな|かね)[。\s]*$|っけ[。\s]*$"
    r"|何(?!か)|なに(?!か)|どう(?!にか|しても)|どこ(?!か)|いつ(?!も|か)|誰(?!か)|だれ(?!か)|どれ|どっち|どちら|どの|いくつ|いくら|なぜ|なんで"
)


def wants_a_deed(wish: str) -> bool:
    """Whether something is to be done, so that an answer alone is not enough."""
    rest = _TO_LOOK.sub("", wish)
    if rest != wish and not _LATER.search(wish):
        return bool(_LEFT.search(rest))
    return bool(_REQUEST.search(wish)) or not _QUESTION.search(wish)


def is_claim(sentence: str, *, deeds: bool = True, looked: bool = False) -> bool:
    """Whether it says that something was done, or is being done, and that can't be so.

    `deeds`: something is to be done. Else it can only be wrong that something was looked at.
    `looked`: something really was looked at before.
    """
    if _ONLY_WORDS.search(sentence) or not _CLAIM.search(sentence):
        return False
    return not looked if _LOOKED.search(sentence) else deeds


def is_past(sentence: str) -> bool:
    claim = _CLAIM.search(sentence)
    return claim is not None and claim["past"] == "した"


class Doubt:
    """Lets an answer through as it comes, sentence by sentence, up to the first that is a claim."""

    def __init__(self, *, deeds: bool = True, looked: bool = False) -> None:
        self._deeds, self._looked = deeds, looked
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
        self.claims = self.claims or is_claim(sentence, deeds=self._deeds, looked=self._looked)
        if self.claims:
            self._kept.append(sentence)
            return ""
        return sentence
