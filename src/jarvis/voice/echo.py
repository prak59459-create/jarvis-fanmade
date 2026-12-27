"""Takes the voice of JARVIS out of what the microphone hears, so that the user can talk in between."""

import logging
from collections.abc import Callable

import numpy as np
import pywebrtc_audio

from .sound import MIC_BLOCK, MIC_RATE, Highpass, Samples

log = logging.getLogger(__name__)

# WebRTC works on 10 ms at a time. 512 samples are not a whole number of those, so its output lags behind.
_STEP = MIC_RATE // 100
_LAG = 128
# The room still answers for so long after the loudspeaker has fallen silent.
_AFTERGLOW = MIC_RATE // 2
# JARVIS has to talk for so long until the filter knows the room. That is a little more than its greeting, or
# it would take the last word of it for somebody else's.
_LEARNING = round(2.5 * MIC_RATE)
# The filter usually leaves less than this share of the voice of JARVIS. If there is no more, nobody else talks.
_LEFTOVER = 0.07


# To compare two sounds: where the bands begin in a spectrum. Below 300 Hz there is little but hum.
_WINDOW = 512
_BANDS = np.round(np.geomspace(300, 3400, 16) * _WINDOW / MIC_RATE).astype(int)
# An echo comes up to so many half windows late, which is what the filter can deal with, and a little more.
_LATEST = 8
_HANN = np.hanning(_WINDOW).astype(np.float32)


def likeness(heard: Samples, played: Samples) -> float:
    """How much the one sounds like the other: 0 is not at all, 1 is the same.

    It goes by how each band gets louder and quieter, which stays what it is in every room. If the filter has
    lost the thread because the computer is busy, this still tells JARVIS from everybody else.
    """
    ours, theirs = _ups_and_downs(played), _ups_and_downs(heard)
    best = 0.0
    for late in range(min(_LATEST, len(theirs))):
        a, b = ours[: len(ours) - late], theirs[late:]
        a, b = a - a.mean(axis=0), b - b.mean(axis=0)
        best = max(best, float((a * b).sum() / np.sqrt(np.square(a).sum() * np.square(b).sum() + 1e-9)))
    return best


def _ups_and_downs(sound: Samples) -> Samples:
    """How loud each band is over time, with a floor under it."""
    if len(sound) < _WINDOW:
        return np.zeros((0, len(_BANDS)), np.float32)
    pieces = np.lib.stride_tricks.sliding_window_view(sound, _WINDOW)[:: _WINDOW // 2] * _HANN
    power: Samples = np.add.reduceat(np.abs(np.fft.rfft(pieces, axis=1)) ** 2, _BANDS, axis=1)
    return np.log(power + 1e-4 * power.max() + 1e-9)


class EchoCanceller:
    """Works in two steps, because no single one is good at both jobs.

    A linear filter learns what the loudspeaker sounds like at the microphone
    and takes away just that. The user stays as they are, so this is what gets
    read. The little that is left of JARVIS could still be taken for somebody
    talking; WebRTC's canceller removes that too, but parts of the user with
    it, so its output only tells whether somebody talks.
    """

    def __init__(self, on_late: Callable[[int], None] = lambda samples: None) -> None:
        """`on_late` is told when the echo comes so much later than what was played that both must be realigned."""
        self._filter = _Filter()
        self._webrtc = pywebrtc_audio.EchoCanceller(MIC_RATE)
        self._lag = _LagFinder()
        self._on_late = on_late
        self._silent = _AFTERGLOW
        self._to_learn = _LEARNING
        self._waiting = np.zeros((2, 0), np.float32)
        self._done = np.zeros(_LAG, np.float32)
        self._heard = self._left = 0.0
        self._rest, self._echo = _Loudness(), _Loudness()

    @property
    def reduction(self) -> float:
        """How much quieter the voice of JARVIS has become lately, in dB."""
        return max(0.0, float(10 * np.log10((self._heard + 1e-9) / (self._left + 1e-9))))

    def __call__(self, near: Samples, far: Samples) -> tuple[Samples, Samples]:
        """What the microphone heard less what the loudspeaker played: once to read, once to notice speech."""
        self._silent = 0 if far.any() else self._silent + len(far)
        if self._silent > _AFTERGLOW:
            if len(self._waiting[0]) or len(self._done) != _LAG:
                self._waiting, self._done = np.zeros((2, 0), np.float32), np.zeros(_LAG, np.float32)
                self._filter.rest()
                self._lag.rest()
            return near, near
        if late := self._lag.feed(near, far):
            log.info("the echo comes %d ms later than expected", late * 1000 // MIC_RATE)
            self._filter = _Filter()
            self._to_learn = _LEARNING
            self._on_late(late)
        clear = np.concatenate(
            [self._filter(near[at : at + _HALF], far[at : at + _HALF]) for at in range(0, len(near), _HALF)]
        )
        self._heard = 0.97 * self._heard + float(np.square(near).mean())
        self._left = 0.97 * self._left + float(np.square(clear).mean())
        nobody = self._rest(clear) < _LEFTOVER * self._echo(near - clear)
        if self._left > self._heard:
            # Nothing is known about the room yet, or there is no echo because the user wears headphones.
            clear = near
        voice = self._without_the_rest(clear, far)
        if self._to_learn > 0:
            # So far too much of JARVIS is left for anybody else to be told from it.
            self._to_learn -= len(far) if far.any() else 0
            nobody = True
        if nobody:
            voice = np.zeros_like(voice)
        return clear, voice

    def _without_the_rest(self, clear: Samples, far: Samples) -> Samples:
        self._waiting = np.concatenate([self._waiting, np.stack([clear, far])], axis=1)
        whole = self._waiting.shape[1] // _STEP * _STEP
        now, self._waiting = self._waiting[:, :whole], self._waiting[:, whole:]
        self._done = np.concatenate([self._done, self._webrtc.process(now[0].copy(), now[1].copy())])
        voice, self._done = self._done[: len(clear)], self._done[len(clear) :]
        return voice


class _Loudness:
    """How loud a stream of sound has been in the last tenths of a second, without the hum."""

    def __init__(self) -> None:
        self._highpass = Highpass()
        self._power = 1e-9

    def __call__(self, block: Samples) -> float:
        self._power += 0.2 * (float(np.square(self._highpass(block)).mean()) - self._power)
        return self._power


_HALF = MIC_BLOCK // 2
_PARTS = 16


class _Filter:
    """An adaptive filter in the frequency domain that does not let the user confuse it.

    It is a Kalman filter for each frequency: it learns fast while only
    JARVIS talks, and hardly at all while what it hears can't be explained by
    what was played. It covers echoes of up to 256 ms.
    """

    _FORGETS = 0.999**2

    def __init__(self) -> None:
        shape = (_PARTS, _HALF + 1)
        self._played = np.zeros(shape, np.complex64)
        self._path = np.zeros(shape, np.complex64)
        self._doubt = np.ones(shape, np.float32)
        self._last = np.zeros(_HALF, np.float32)
        self._rest = np.zeros(_HALF + 1, np.float32)

    def rest(self) -> None:
        """What was played before the pause is over; how the room sounds stays known."""
        self._played[:] = 0
        self._last[:] = 0

    def __call__(self, near: Samples, far: Samples) -> Samples:
        self._played = np.roll(self._played, 1, axis=0)
        self._played[0] = np.fft.rfft(np.concatenate([self._last, far]))
        self._last = far
        echo = np.fft.irfft((self._path * self._played).sum(axis=0))[_HALF:]
        clear = near - echo.astype(np.float32)
        wrong = np.fft.rfft(np.concatenate([np.zeros(_HALF, np.float32), clear]))
        # What the filter can't explain: noise, or the user.
        self._rest = 0.8 * self._rest + 0.2 * np.abs(wrong) ** 2
        explained = 0.5 * (self._doubt * np.abs(self._played) ** 2).sum(axis=0)
        trust = (
            self._doubt
            * self._played.conj()
            / (explained + np.maximum(self._rest, np.abs(wrong) ** 2) + 1e-6)
        )
        step = np.fft.irfft(trust * wrong, axis=1)
        # An echo comes after the sound, so half of what comes out of the transform means nothing.
        step[:, _HALF:] = 0
        self._path = (self._path + np.fft.rfft(step, axis=1)).astype(np.complex64)
        known = self._FORGETS * (1 - 0.5 * (trust * self._played).real) * self._doubt
        self._doubt = (known + (1 - self._FORGETS) * np.abs(self._path) ** 2).astype(np.float32)
        return clear


class _LagFinder:
    """Finds out how much later than expected the echo comes, by comparing what was heard with what was played."""

    _LENGTH = 2 * MIC_RATE
    # Echoes that come up to 100 ms late are easy for the filter.
    _EASY = range(0, MIC_RATE // 10)
    _TARGET = MIC_RATE // 50
    _FARTHEST = MIC_RATE // 2
    _SURE = 12.0

    def __init__(self) -> None:
        self._near = np.zeros(self._LENGTH, np.float32)
        self._far = np.zeros(self._LENGTH, np.float32)
        self._new = 0
        self._seen: int | None = None

    def rest(self) -> None:
        self._near[:] = self._far[:] = 0
        self._new = 0

    def feed(self, near: Samples, far: Samples) -> int:
        """By how many samples to move, or 0 when all is well or nothing is known."""
        for past, now in ((self._near, near), (self._far, far)):
            past[: -len(now)] = past[len(now) :]
            past[-len(now) :] = now
        self._new += len(near)
        if self._new < MIC_RATE // 2:
            return 0
        self._new = 0
        lag = self._measure()
        if lag is None or lag in self._EASY:
            self._seen = None
            return 0
        # Once is chance.
        if self._seen is None or abs(lag - self._seen) > _STEP // 2:
            self._seen = lag
            return 0
        self._seen = None
        self.rest()
        return lag - self._TARGET

    def _measure(self) -> int | None:
        size = 2 * self._LENGTH
        both = np.fft.rfft(self._near, size) * np.fft.rfft(self._far, size).conj()
        likeness = np.fft.irfft(both / (np.abs(both) + 1e-9), size)
        likeness = np.concatenate([likeness[-self._FARTHEST :], likeness[: self._FARTHEST]])
        best = int(np.abs(likeness).argmax())
        if abs(likeness[best]) < self._SURE * float(np.sqrt(np.square(likeness).mean())):
            return None
        return best - self._FARTHEST
