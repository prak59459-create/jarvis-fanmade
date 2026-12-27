"""Keeps what the loudspeaker plays, so that JARVIS knows its own voice when it comes back to its microphone."""

import threading
import time

import numpy as np

from .sound import MIC_RATE, Samples


class Reference:
    """What the loudspeaker plays, for the ear to know which sounds are its own.

    The two devices run side by side, each with a clock of its own, and hand
    over their sound in uneven pieces. When a stream began is worked out from
    all its pieces so far: the average is right even if no single one comes
    on time.
    """

    _KEEP = 3 * MIC_RATE
    _JUST_NOW = MIC_RATE // 20
    # The echo has to come after the sound, so it is expected a little too early.
    _EARLY = 0.02

    def __init__(self) -> None:
        # How long the devices say they take, in seconds.
        self.latency_in = self.latency_out = 0.0
        # By how much that is wrong, in samples.
        self._late = 0
        self._lock = threading.Lock()
        self._played = np.zeros(self._KEEP, np.float32)
        self._out, self._in = _Clock(), _Clock()

    def move(self, samples: int) -> None:
        """The echo has turned out to come so much later than expected."""
        with self._lock:
            self._late += samples

    def played(self, samples: Samples) -> None:
        """The loudspeaker was just handed these samples (at the rate of the microphone)."""
        with self._lock:
            self._out.tick(len(samples))
            places = np.arange(self._out.count, self._out.count + len(samples)) % self._KEEP
            self._played[places] = samples
            self._out.count += len(samples)

    def latest(self) -> Samples:
        """What the loudspeaker was handed last."""
        with self._lock:
            return self._played[np.arange(self._out.count - self._JUST_NOW, self._out.count) % self._KEEP]

    def beside(self, count: int) -> Samples:
        """What could be heard from the loudspeaker while the microphone recorded its last `count` samples."""
        with self._lock:
            self._in.count += count
            self._in.tick(count)
            took = self.latency_in + self.latency_out - self._EARLY
            apart = self._in.start - self._out.start - took
            first = self._in.count - count + round(apart * MIC_RATE) - self._late
            places = np.arange(first, first + count)
            known = (places >= max(0, self._out.count - self._KEEP)) & (places < self._out.count)
            return np.where(known, self._played[places % self._KEEP], np.float32(0))


class _Clock:
    """Knows when a stream began."""

    _MEMORY = 20.0
    _LOST = 0.2

    def __init__(self) -> None:
        self.count = 0
        self.start = 0.0
        self._pieces = 0

    def tick(self, piece: int) -> None:
        """Another piece has come; `count` samples were due before now."""
        start = time.perf_counter() - self.count / MIC_RATE
        if abs(start - self.start) > self._LOST:
            # It has only just begun, or it has stood still for a while.
            self.start, self._pieces = start, 0
        self._pieces += 1
        self.start += (start - self.start) * max(1 / self._pieces, piece / MIC_RATE / self._MEMORY)
