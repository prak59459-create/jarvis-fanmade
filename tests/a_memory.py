"""Stand-ins for the model that knows what words mean, and for the one that reads a talk again."""

import json
from collections.abc import Sequence
from typing import Any

import httpx
import numpy as np

from jarvis.core.ollama import OllamaModel, Resident
from jarvis.memory.meaning import SIZE, Meaning, Vector

# What belongs together. Every line is a direction in which a text can point.
_TOPICS = (
    ("コーヒー", "ワイン", "飲み", "お茶"),
    ("アレルギー", "食べ", "夕飯", "料理", "献立"),
    ("誕生日", "プレゼント", "記念日"),
    ("猫", "ペット", "モモ", "飼"),
    ("車", "ナンバー", "駐車"),
    ("有給", "休暇", "休み", "申請"),
    ("旅行", "京都", "宿"),
    ("会議", "ロゴ", "議事録"),
)


class Meant(Meaning):
    """Knows a few words, and what they have to do with each other."""

    def __init__(self) -> None:
        super().__init__(OllamaModel(httpx.AsyncClient(), "meant", {}, "0"))
        self.there = True
        self.asked: list[str] = []

    async def of_question(self, text: str) -> Vector | None:
        self.asked.append(text)
        return self._of(text) if self.there else None

    async def of_texts(self, texts: Sequence[tuple[str, str]]) -> Vector | None:
        return np.stack([self._of(f"{title} {text}") for title, text in texts]) if self.there else None

    def _of(self, text: str) -> Vector:
        row = np.zeros(SIZE, np.float32)
        for at, topic in enumerate(_TOPICS):
            row[at] = sum(word in text for word in topic)
        row[-1] = 0.0 if row.any() else 1.0
        return np.asarray(row / np.linalg.norm(row), np.float32)


class Reader:
    """The expert, as far as it fills in forms."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.asked: list[str] = []
        # Whether it is in memory
        self.there = True

    async def resident(self) -> Resident | None:
        return Resident("reader", 1, 1) if self.there else None

    async def fill_in(self, messages: Sequence[Any], form: dict[str, Any], *, max_tokens: int) -> str:
        self.asked.append(messages[-1]["content"])
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
