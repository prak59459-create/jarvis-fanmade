"""A little grammar: from what something is called, 「電気を消す」, to 「電気を消します」 and 「電気を消して」."""

import re

_POLITE = dict(zip("うくぐすつぬぶむる", "いきぎしちにびみり", strict=True))
_PLEASE = {
    **dict.fromkeys("うつる", "って"),
    **dict.fromkeys("ぬぶむ", "んで"),
    "く": "いて",
    "ぐ": "いで",
    "す": "して",
}
# 「食べる」 only loses its last letter; 「取る」 does not. After a Chinese character nobody can tell which it is.
_LOSES_RU = re.compile(r"(?:[いきぎしじちにひびみりえけげせぜてでねへべめれ]|(?<!お)[見寝出着煮得経居])る$")
_KEEPS_RU = re.compile(r"(?:[切入走帰知減限滑握散要]|はい|かえ|はし|しゃべ|き)る$")
# Not 「休憩しよう」 and 「行こう」
_IS_VERB = re.compile(r"(?:する|くる|[ぁ-ん一-龯][うくぐすつぬぶむる])(?<![こごそとのぼもよろ]う)$")


def is_verb(text: str) -> bool:
    """Whether it ends as a verb does in its plain form."""
    return bool(_IS_VERB.search(text))


def polite(plain: str) -> str:
    """「電気を消す」 → 「電気を消します」"""
    return _with(plain, "ます", _POLITE)


def please(plain: str) -> str:
    """「電気を消す」 → 「電気を消して」"""
    if plain.endswith(("行く", "いく")):
        return f"{plain[:-1]}って"
    return _with(plain, "て", _PLEASE)


def _with(plain: str, end: str, changes: dict[str, str]) -> str:
    if plain.endswith("する"):
        return f"{plain[:-2]}し{end}"
    if plain.endswith(("来る", "くる")):
        return f"{plain[:-2]}{'来' if plain.endswith('来る') else 'き'}{end}"
    if _LOSES_RU.search(plain) and not _KEEPS_RU.search(plain):
        return f"{plain[:-1]}{end}"
    if plain[-1:] not in changes:
        return plain
    return plain[:-1] + changes[plain[-1]] + (end if changes is _POLITE else "")
