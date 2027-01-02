"""Weeks of JARVIS in minutes: everything that a day brings happens again and again, while nobody waits for the time to
pass. Each line tells what JARVIS takes up at the end of a day.

uv run python e2e/weeks.py DAYS
"""

import logging
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "tests"))
import pytest
from a_household import BEGINS, Household, Reading
from fast_motion import run

# What may come on top in a day once everything has its place: thousands of things, and MiB
_THINGS, _MEMORY = 0.5, 1.5


def main(days: int) -> bool:
    began = time.perf_counter()
    with tempfile.TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        house = Household(Path(folder))
        house.moves_in(patch)
        print("  ".join(f"{name:>8}" for name in Reading.__dataclass_fields__), flush=True)
        now = time.perf_counter
        try:
            run(
                BEGINS,
                lambda: house.live(
                    days, lambda reading: print(reading, f"  {now() - began:5.0f} s", flush=True)
                ),
            )
        finally:
            logging.shutdown()
    print(f"{house.answered} answers, {dict(house.rings)}, {dict(house.problems)}, {dict(house.web.served)}")
    middle, last = house.readings[days // 3], house.readings[-1]
    for name, most in (("things", _THINGS), ("memory", _MEMORY)):
        more = (getattr(last, name) - getattr(middle, name)) / max(1, last.day - middle.day)
        print(f"{name}: {more:+.2f} a day")
        if more > most:
            return False
    return house.rings["alarm"] == days and last.tasks == middle.tasks


if __name__ == "__main__":
    sys.exit(0 if main(int(sys.argv[1])) else 1)
