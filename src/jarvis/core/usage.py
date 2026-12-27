"""Keeps a record of every request that leaves the computer, and holds JARVIS to its limits."""

import json
import logging
from collections import Counter
from datetime import datetime
from pathlib import Path

from .cloud import PROVIDERS, Receipt

log = logging.getLogger(__name__)


class Usage:
    """One line per request in a file per month: when, to whom, what for and how much, but not what was said."""

    def __init__(self, folder: Path, *, daily_requests: int, monthly_dollars: float) -> None:
        self._folder = folder
        self._daily_requests = daily_requests
        self._monthly_dollars = monthly_dollars
        self._month = ""
        self._dollars = 0.0
        self._requests: Counter[str] = Counter()

    @property
    def requests_left(self) -> int:
        """How many more requests JARVIS may send today."""
        self._catch_up()
        return max(0, self._daily_requests - self.requests_today())

    @property
    def may_spend(self) -> bool:
        """Whether JARVIS may use what costs money."""
        self._catch_up()
        return self._dollars < self._monthly_dollars

    def requests_today(self, provider: str | None = None) -> int:
        self._catch_up()
        today = f"{datetime.now():%Y-%m-%d}"
        return sum(
            count
            for key, count in self._requests.items()
            if key.startswith(today) and (provider is None or key.endswith(f" {provider}"))
        )

    def dollars_this_month(self) -> float:
        self._catch_up()
        return self._dollars

    def summary(self) -> str:
        """For the user."""
        counts = "、".join(f"{p.name} {self.requests_today(p.id)} 回" for p in PROVIDERS.values())
        return (
            f"今日クラウドの AI に送った回数: {counts}（今日はあと {self.requests_left} 回まで）\n"
            f"OpenRouter の今月の料金: {self.dollars_this_month():.3f} ドル"
        )

    def record(
        self, provider: str, model: str, purpose: str, receipt: Receipt, seconds: float, end: str
    ) -> None:
        self._catch_up()
        now = datetime.now()
        line = {
            "at": now.isoformat(timespec="seconds"),
            "provider": provider,
            "model": model,
            "for": purpose,
            "end": end,
            "first": round(receipt.first_piece, 2),
            "seconds": round(seconds, 2),
            "in": receipt.prompt_tokens,
            "out": receipt.answer_tokens,
            "dollars": receipt.cost,
        }
        self._count(line)
        try:
            self._folder.mkdir(parents=True, exist_ok=True)
            with self._file(now).open("a", encoding="utf-8") as file:
                file.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError as error:
            log.warning("the usage of %s was not written down: %s", provider, error)

    def _catch_up(self) -> None:
        """Reads what was used this month, at the first look and when a new month begins."""
        month = f"{datetime.now():%Y-%m}"
        if month == self._month:
            return
        self._month, self._dollars = month, 0.0
        self._requests.clear()
        try:
            lines = self._file(datetime.now()).read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        for line in lines:
            try:
                self._count(json.loads(line))
            except (ValueError, KeyError, TypeError):
                log.warning("a line in the record of usage can't be read")

    def _count(self, line: dict[str, object]) -> None:
        self._requests[f"{str(line['at'])[:10]} {line['provider']}"] += 1
        self._dollars += float(str(line.get("dollars") or 0))

    def _file(self, now: datetime) -> Path:
        return self._folder / f"cloud-{now:%Y-%m}.jsonl"
