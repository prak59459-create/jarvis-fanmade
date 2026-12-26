"""Two devices with clocks of their own, in made-up time."""

import numpy as np
import pytest

from jarvis.voice.reference import Reference
from jarvis.voice.sound import MIC_BLOCK, MIC_RATE, Samples


class Devices:
    """A loudspeaker that asks for 10 ms at a time and a microphone that gives 32 ms, both a little uneven."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, late: float = 0.0, fast: float = 1.0) -> None:
        self.reference = Reference()
        self.reference.latency_out, self.reference.latency_in = 0.09, 0.05
        self._now = 0.0
        self._late = late
        self._fast = fast
        self._rng = np.random.default_rng(1)
        self.played = self._rng.normal(0, 0.1, 40 * MIC_RATE).astype(np.float32)
        monkeypatch.setattr("jarvis.voice.reference.time.perf_counter", lambda: self._now)

    def run(self, seconds: float) -> list[tuple[int, Samples]]:
        """Which sample of the loudspeaker each block of the microphone began with, and what was found for it."""
        events = [(k * 0.01 / self._fast + self._uneven(), "out", k) for k in range(int(seconds * 100))]
        events += [(k * 0.032 + 0.5 + self._uneven(), "in", k) for k in range(int((seconds - 0.5) / 0.032))]
        found = []
        for when, what, k in sorted(events):
            self._now = when
            if what == "out":
                self.reference.played(self.played[k * 160 : (k + 1) * 160])
            else:
                heard = (k - 1) * 0.032 + 0.5 - 0.05 - 0.09 - self._late
                found.append((round(heard * MIC_RATE), self.reference.beside(MIC_BLOCK)))
        return found

    def _uneven(self) -> float:
        return float(self._rng.uniform(0, 0.008))


def offset(devices: Devices, found: list[tuple[int, Samples]]) -> float:
    """How much earlier than the echo the found sound is, in seconds, for the last block."""
    place, sound = found[-1]
    around = devices.played[place - 3200 : place + 3200 + MIC_BLOCK]
    return (3200 - int(np.correlate(around, sound, "valid").argmax())) / -MIC_RATE


@pytest.mark.parametrize("fast", [1.0, 1.0001])
def test_what_is_playing_is_found(monkeypatch: pytest.MonkeyPatch, fast: float) -> None:
    devices = Devices(monkeypatch, fast=fast)
    found = devices.run(30)
    # A little ahead of the echo, which can only come after the sound.
    assert offset(devices, found) == pytest.approx(0.02, abs=0.012)


def test_it_can_be_corrected(monkeypatch: pytest.MonkeyPatch) -> None:
    devices = Devices(monkeypatch, late=0.1)
    devices.reference.move(int(0.1 * MIC_RATE))
    assert offset(devices, devices.run(10)) == pytest.approx(0.02, abs=0.012)


def test_nothing_was_played() -> None:
    assert not Reference().beside(MIC_BLOCK).any()


def test_a_loudspeaker_that_stopped_long_ago(monkeypatch: pytest.MonkeyPatch) -> None:
    devices = Devices(monkeypatch)
    devices.run(2)
    for k in range(100):
        devices._now = 2 + k * 0.032
        last = devices.reference.beside(MIC_BLOCK)
    assert not last.any()
