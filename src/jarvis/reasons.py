"""Why somebody wants something, which is often said first: 「暑いから冷房をつけて」, 「明日は早いので6時に起こして」."""

import re

# A verb, an adjective or 「だ」 stands before it, so it is not that of 「明日から」, 「7時から」 or 「飲んで」.
_LINK = (
    r"(?:(?<=[うくぐすつぬぶむるいだな])|(?<=た)(?<!あした))"
    r"(?:から|(?:もの|もん|ん|の)で|けれども|けれど|けど|(?:が|し)(?=、))(?:さ|ね)?、*"
)
_WHY = re.compile(rf"(?P<why>..+?){_LINK}(?P<wish>(?:(?!{_LINK}.).)+)")

# What says nothing about which lamp or which window is meant
_PLAIN = re.compile(
    r"(?:もう|ちょっと|少し|すごく|とても|なんか|何か|さすがに|そろそろ|今から|これから|今|私|僕|俺|みんな|は|が|も|、)*"
    r"(?:暑い|暑くなってきた|寒い|寒くなってきた|暗い|暗くなってきた|明るい|まぶしい|眩しい|うるさい|眠い|疲れた|飽きた"
    r"|(?:お昼寝を?|昼寝を?)?(?:寝る|起きた)|休む|休憩(?:を)?する|(?:出|で)(?:かける|掛ける)|行く|行ってくる|帰(?:る|った|ってきた)"
    r"|(?:もう)?(?:終わった|大丈夫|いい|いらない|要らない|使わない|見ない|聞かない)"
    r"|(?:映画|テレビ|動画|アニメ|ドラマ)を?見る|(?:本を?)?読む|(?:ご飯を?|ごはんを?|お昼を?)?食べる"
    r"|(?:仕事|勉強|作業|掃除|料理|ゲーム|会議|電話|集中)(?:を|が)?(?:する|したい|始める|始まる|中|来た|かかってきた)?"
    r"|(?:お客さん|友達|客|人|誰か)が(?:来る|来た|来ている|来てる))"
    r"(?:の|ん)?(?:だ|です|な)?"
)


def split(text: str) -> tuple[str, str] | None:
    """Why, and what is wanted. `text` has no spaces; None if nobody says why."""
    found = _WHY.fullmatch(text)
    return (found["why"], found["wish"]) if found else None


def beside(text: str) -> str:
    """What is wanted, if the reason adds nothing to it. Otherwise nothing."""
    parts = split(re.sub(r"\s+", "", text))
    return parts[1] if parts and _PLAIN.fullmatch(parts[0]) else ""
