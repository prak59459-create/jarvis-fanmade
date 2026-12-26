"""Notices two claps of the hands among everything the microphone hears."""

from dataclasses import dataclass, field
from importlib import resources

import numpy as np
import numpy.typing as npt

from .sound import MIC_RATE, Highpass, Samples

# Levels are looked at in slots of 4 ms.
_SLOT = MIC_RATE // 250
_SLOTS = 250
# Something sudden is this much louder than the 60 ms before it, in dB.
_RISE = 10.0
_FAINTEST = -55.0
_BEFORE = 16
# Two sudden sounds are at least this many slots apart; what comes sooner belongs to the first.
_APART = 12
# So many slots after a sound began, enough of it has been heard to tell what it is.
_KNOWN = 48
_REMEMBERED = 2 * _SLOTS

# The picture of a sound: 16 bands in 20 steps of 8 ms, from 40 ms before it.
_BANDS = 16
_STEPS = 20
_HOP = 128
_WINDOW = 256
_LEAD = 5 * _HOP
_PICTURE = _HOP * (_STEPS - 1) + _WINDOW


@dataclass
class Sudden:
    """A sound that came out of nothing. `slot` is when, in 4 ms since the start."""

    slot: int
    level: float
    # These are known a little later. The score is above 0 if it is rather a clap than something else, and
    # `before` is how loud the second before it was on average.
    score: float | None = None
    look: Samples = field(default_factory=lambda: np.zeros(0, np.float32), repr=False)
    before: float = 0.0
    # Whether it has been looked at as the second of two claps.
    done: bool = False

    @property
    def second(self) -> float:
        return self.slot / _SLOTS


class ClapDetector:
    """Says when somebody has clapped twice.

    One clap is told from a knock, a key or a door by a small neural net that
    looks at the sound. That alone would go wrong several times an hour, so
    two are wanted that are alike, at the pace of somebody who claps to be
    heard, with nothing nearly as loud around them.
    """

    # Seconds from one clap to the next.
    _PACE = (0.15, 0.8)
    _ALIKE = 10.0
    _QUIET_BEFORE = 0.6
    _QUIET_AFTER = 0.45
    # What is this much quieter than the claps does not count as another one.
    _NEAR = 12.0
    # Both claps together, and each of them alone.
    _SURE = -3.0
    _POSSIBLE = -3.0
    # They are made by the same hands in the same room.
    _SIMILAR = 0.7
    # How much louder they are than what was going on before them.
    _STANDS_OUT = 15.0

    def __init__(self, weakest: float) -> None:
        """`weakest`: how loud a clap is at least, in dB."""
        self.weakest = weakest
        self.sudden: list[Sudden] = []
        self._net = _Net()
        self._highpass = Highpass()
        self._sound = np.zeros(_REMEMBERED * _SLOT, np.float32)
        self._levels = np.full(_REMEMBERED, -110.0)
        # How many slots have gone by.
        self._now = 0

    def feed(self, block: Samples) -> bool:
        """Takes the next piece of sound; True when with it the second of two claps is over."""
        new = len(block) // _SLOT
        clear = self._highpass(block).reshape(new, _SLOT)
        self._sound = np.concatenate([self._sound[len(block) :], block])
        levels = 10 * np.log10(np.square(clear).mean(axis=1) + 1e-11)
        self._levels = np.concatenate([self._levels[new:], levels])
        self._now += new
        for ago in range(new, 0, -1):
            self._look(_REMEMBERED - ago)
        for sound in self.sudden:
            if sound.score is None and self._now - sound.slot >= _KNOWN:
                self._judge(sound)
        self.sudden = [s for s in self.sudden if self._now - s.slot < _REMEMBERED - _BEFORE]
        if self._clapped_twice():
            self.sudden.clear()
            return True
        return False

    def _look(self, at: int) -> None:
        """Notes a sound that begins suddenly in this slot, and how loud it gets."""
        level = float(self._levels[at])
        slot = self._now - _REMEMBERED + at
        last = self.sudden[-1] if self.sudden else None
        if last and slot - last.slot < 4:
            last.level = max(last.level, level)
            return
        loudest = self._levels[at - _BEFORE : at - 1].max()
        if level > _FAINTEST and level - loudest > _RISE and (not last or slot - last.slot >= _APART):
            self.sudden.append(Sudden(slot, level))

    def _judge(self, sound: Sudden) -> None:
        at = sound.slot - self._now + _REMEMBERED
        begin = at * _SLOT - _LEAD
        sound.look = picture(self._sound[begin : begin + _PICTURE])
        sound.score = self._net(sound.look)
        before = np.power(10, self._levels[max(0, at - _SLOTS) : at - 2] / 10).mean()
        sound.before = 10 * float(np.log10(before))

    def _clapped_twice(self) -> bool:
        for number, second in enumerate(self.sudden):
            # Later on it may look different, because what came before is forgotten.
            if not second.done and (self._now - second.slot) / _SLOTS >= self._QUIET_AFTER:
                second.done = True
                if any(self._belong_together(first, second) for first in self.sudden[:number]):
                    return True
        return False

    def _belong_together(self, first: Sudden, second: Sudden) -> bool:
        assert first.score is not None
        assert second.score is not None
        least, most = self._PACE
        if (
            not least <= second.second - first.second <= most
            or min(first.level, second.level) < self.weakest
            or abs(first.level - second.level) > self._ALIKE
            or min(first.score, second.score) < self._POSSIBLE
            or first.score + second.score < self._SURE
            or min(first.level, second.level) - first.before < self._STANDS_OUT
            or np.corrcoef(first.look, second.look)[0, 1] < self._SIMILAR
        ):
            return False
        loud = min(first.level, second.level) - self._NEAR
        return not any(
            other.level > loud
            and first.second - self._QUIET_BEFORE < other.second < second.second + self._QUIET_AFTER
            for other in self.sudden
            if other is not first and other is not second
        )


def picture(sound: Samples) -> Samples:
    """How loud each band is over time, compared with the loudest."""
    pieces = np.lib.stride_tricks.sliding_window_view(sound, _WINDOW)[::_HOP] * _HANN
    power = np.square(np.abs(np.fft.rfft(pieces, axis=1)), dtype=np.float32) @ _FILTERS.T
    level: Samples = 10 * np.log10(power + 1e-9)
    look: Samples = np.maximum(level - level.max(), -60) / 20 + 1.5
    return look.ravel().astype(np.float32)


def _filters() -> Samples:
    """Triangular bands that get wider towards the top, as the ear hears them (150 Hz to 8 kHz)."""
    low, high = (2595 * np.log10(1 + f / 700) for f in (150, MIC_RATE / 2))
    edges = 700 * (10 ** (np.linspace(low, high, _BANDS + 2) / 2595) - 1)
    frequencies = np.fft.rfftfreq(_WINDOW, 1 / MIC_RATE)
    up = (frequencies - edges[:-2, None]) / (edges[1:-1] - edges[:-2])[:, None]
    down = (edges[2:, None] - frequencies) / (edges[2:] - edges[1:-1])[:, None]
    filters: npt.NDArray[np.float64] = np.maximum(0, np.minimum(up, down))
    return filters.astype(np.float32)


_HANN = np.hanning(_WINDOW).astype(np.float32)
_FILTERS = _filters()


class _Net:
    """One hidden layer, trained by tools/train_claps.py."""

    def __init__(self) -> None:
        with resources.files(__package__).joinpath("claps.npz").open("rb") as file, np.load(file) as saved:
            self._first, self._bend, self._second, self._last = (
                saved[name].astype(np.float32) for name in ("first", "bend", "second", "last")
            )

    def __call__(self, look: Samples) -> float:
        hidden = np.maximum(look @ self._first + self._bend, 0)
        return float((hidden @ self._second + self._last)[0])
