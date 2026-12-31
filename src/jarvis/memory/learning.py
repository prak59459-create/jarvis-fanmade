"""Goes through a talk once it is over: what it was about, and what the user has told about themself."""

import json
import logging
import re
from collections.abc import Sequence
from typing import NamedTuple

from ..core import instant
from ..core.conversation import Turn
from ..core.ollama import OllamaModel
from . import letters
from .notes import LONGEST

log = logging.getLogger(__name__)

_MOST_FACTS = 3
# What the model gets to read of a long talk is its end.
_MOST_LETTERS = 4000
_FORM = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "facts": {"type": "array", "maxItems": _MOST_FACTS, "items": {"type": "string"}},
    },
    "required": ["summary", "facts"],
}
_TASK = """次の会話を読んで、JSON で答えてください。

summary: 何について話し、どうなったかを、1文で書きます。固有名詞は残します。
facts: 持ち主が、自分や家族や持ち物について自分の言葉で話したことのうち、何か月たっても変わらず、次に話すときに役立つことを書きます。

facts の決まり:
- 1つにつき1文で、「コーヒーはブラックが好き」「妹は大阪に住んでいる」のように、それだけ読んで分かるように書きます。
- 持ち主が確かに言ったことだけを書きます。質問しただけのこと、推測、ジャービスが言ったことは書きません。
- 今日や今週だけのこと、気分、していた作業は書きません。
- 病気、お金、パスワード、番号、他人の秘密は書きません。
- なければ、空にします。ほとんどの会話では空になります。

例:
持ち主: 富士山って何メートル？
→ {"summary": "富士山の高さを調べた。", "facts": []}
持ち主: うちの猫、モモっていうんだけど、最近よく水を飲むんだよね
→ {"summary": "猫のモモがよく水を飲むことを相談した。", "facts": ["モモという猫を飼っている"]}
持ち主: 今日は疲れたから、簡単な夕飯がいいな
→ {"summary": "簡単な夕飯の献立を相談した。", "facts": []}"""

# What nobody should find written down, whoever has said it
SECRET = re.compile(
    r"(パスワード|パスコード|暗証番号|合言葉|セキュリティ ?コード|秘密の質問|口座番号|(クレジット|キャッシュ)?カード(の)?番号|マイナンバー"
    r"|\bpin\b|api ?キー|秘密鍵|password)(?!(を|は|が)?(忘れ|変え|変更|管理)).*[0-9A-Za-z]{3,}|(\d[ -]?){13,}",
    re.I,
)


# What somebody tells before they ask: 「妹の誕生日が5月3日なんだけど、何がいい？」
_BEFORE_A_QUESTION = re.compile(r".*(?:け(?:れ)?ども?|んで|ので|から|のに|[だすた]が|[して](?=、))", re.S)


class Learned(NamedTuple):
    summary: str
    facts: tuple[str, ...]


async def learn(model: OllamaModel, talk: Sequence[Turn]) -> Learned:
    """Lets the model read a talk. Raises ModelError if it can't."""
    lines = "\n".join(f"持ち主: {turn.user}\nジャービス: {turn.reply[:300]}" for turn in talk)[
        -_MOST_LETTERS:
    ]
    said = await model.fill_in(
        [{"role": "system", "content": _TASK}, {"role": "user", "content": f"会話:\n{lines}"}],
        _FORM,
        max_tokens=400,
    )
    try:
        found = json.loads(said)
        summary, facts = str(found["summary"]), [str(fact) for fact in found["facts"]]
    except (ValueError, KeyError, TypeError) as error:
        log.warning("nothing was learned from a talk: %s in %r", error, said[:200])
        return Learned("", ())
    own_words = "\n".join(_told(turn.user) for turn in talk)
    return Learned(
        summary.strip()[:LONGEST],
        tuple(fact.strip() for fact in facts[:_MOST_FACTS] if _is_from(fact, own_words)),
    )


def _told(text: str) -> str:
    """What the user tells in it. Who asks about a hotel in 京都 has not said that they live there."""
    if instant.work_for(text) is None:
        return text
    before = _BEFORE_A_QUESTION.match(text)
    return before[0] if before else ""


def _is_from(fact: str, own_words: str) -> bool:
    """Whether the user really has said so. The model may have made it up, or taken it from a page."""
    about = letters.content(fact)
    said = about & letters.content(own_words)
    return 3 < len(fact) <= LONGEST and not SECRET.search(fact) and len(said) > 0.6 * len(about) > 0
