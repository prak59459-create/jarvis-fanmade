"""Some days of JARVIS go by in fast motion, with everything that a day brings. `e2e/weeks.py` takes longer."""

from pathlib import Path

import pytest
from a_household import BEGINS, Household
from fast_motion import run


def test_some_days(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    house = Household(tmp_path)
    house.moves_in(monkeypatch, hurry=True)
    run(BEGINS, lambda: house.live(3))
    first, _, last = house.readings
    assert house.rings == {"alarm": 3, "timer": 3, "note": 3}
    # Every night Ollama and VOICEVOX are gone for a while, and nothing else happens.
    assert sorted(house.problems.values()) == [3, 3]
    assert all("止まったまま" in text for text in house.problems)
    assert last.tasks == first.tasks
    assert last.threads <= first.threads + 3 and last.open <= first.open + 3
    assert last.things - first.things < 10
    assert last.copies == 4
