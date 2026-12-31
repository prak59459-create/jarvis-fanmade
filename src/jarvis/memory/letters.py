"""Finds words in Japanese text, which has no spaces between them: by the pairs of letters that they are made of."""

import re
import unicodedata
from itertools import pairwise

_RUN = re.compile(r"[a-z0-9]+|[ぁ-んァ-ヶー一-龯々〆]+")
_LATIN = re.compile(r"[a-z0-9]+")
_KANA = re.compile(r"[ぁ-ん]")
_TELLING = re.compile(r"[a-z0-9]+|[ァ-ヶー]{2,}|[一-龯々〆]")
# Pairs that are in every other sentence, whatever it is about
_COMMON = """
ある あと いう いた いて いと いま いる うに えて おい おく おり かな から かれ がい が何 くだ くれ けど こと この
さい さん しい した して しま しょ すか する すん せん そう その たい たと たの だけ だっ ださ ちょ っか った っと
っち って てい てお てく てた てる です では でし でも とい とか とこ とき との とは ない なか なこ なの なっ など
なに なん にし には ので のは のに のも はい はな ほう まし ます また まで まと まり みた もう もの やっ よう よね
より られ るか るこ るの れた れて れる わか んか んで んだ をし を教 教え 何か んの んな んと りま える ませ でき
ると きま たら れば えま つな あり ても べて なら にも のよ それ けで るも いつ けて きは らな れま えた きる があ
どう ける めて かめ わり すと での すぐ めま こえ いな せる ほか けれ とが くら とを きな なけ いこ わな いく にす
きい かの けを てか いの ごと せま はど れな いい ぐに しな べる これ きの わっ のを まる わる るま まま いで のと
され うな かけ しく めた なく ほど ずに さな らい つも ばれ まっ のま やめ えら かる せて たた びま きさ べま なが
かか つの くと うの えを しか くな けま とに をや かせ かっ をす きに とめ につ つい なし けた のあ らは かし にな
への るよ みな げる すべ どの がな くて けな かを はあ きた なる よく どっ ちが だと がで りの くし わせ ため いか
たく にあ みま うか けら つで るな とし たも ての ょう れは こで れを さを えが れも て教 は教 も教
"""
_EVERYWHERE = frozenset(_COMMON.split())


def _plain(text: str) -> str:
    return unicodedata.normalize("NFKC", text).lower()


def _pieces(text: str) -> list[str]:
    """Latin words, pairs of Japanese letters, and letters that stand alone."""
    pieces = []
    for run in _RUN.findall(_plain(text)):
        if len(run) == 1 or _LATIN.fullmatch(run):
            pieces.append(run)
        else:
            pieces += [pair for pair in map("".join, pairwise(run)) if pair not in _EVERYWHERE]
    return pieces


def _says(piece: str) -> float:
    """How much a piece tells: two Kanji or Katakana the most, Hiragana hardly anything."""
    if len(piece) == 1 and not piece.isascii():
        return 0.2 if _KANA.fullmatch(piece) else 0.7
    return (1.0, 0.6, 0.2)[min(2, len(_KANA.findall(piece)))]


def share(of: str, text: str) -> float:
    """How much of the one is in the other, from 0 to 1."""
    there, latin = _plain(text), set(_LATIN.findall(_plain(text)))
    wanted = {piece: _says(piece) for piece in _pieces(of)}
    found = sum(says for piece, says in wanted.items() if piece in (latin if piece.isascii() else there))
    return found / sum(wanted.values()) if wanted else 0.0


def likeness(one: str, other: str) -> float:
    """The same for two texts of which either may be the longer one."""
    return max(share(one, other), share(other, one))


def content(text: str) -> set[str]:
    """What tells what a text is about, however the sentence is put: Kanji, and names in Katakana and Latin."""
    return set(_TELLING.findall(_plain(text)))


def for_index(text: str) -> str:
    """The pieces as the full-text search of SQLite wants them: as words with spaces between them."""
    return " ".join(_pieces(text))


def for_search(text: str) -> str:
    """The same as a question to it: any of the pieces, and the more the better."""
    pieces = dict.fromkeys(_pieces(text))
    # A letter alone is the beginning of a pair.
    return " OR ".join(f'"{piece}"' + "*" * (len(piece) == 1) for piece in pieces)
