"""Sound as the rest of JARVIS sees it: arrays of samples between -1 and 1, one channel."""

import math

import numpy as np
import numpy.typing as npt

Samples = npt.NDArray[np.float32]

MIC_RATE = 16000
MIC_BLOCK = 512
SPEAKER_RATE = 24000

# Below this, in Hz, there is mostly hum and rumble.
_HUM = 500
_TAPS = 64


class AudioError(Exception):
    """No sound can be recorded or played; the message says why, for the user."""


def resample(sound: Samples, rate: int, new_rate: int) -> Samples:
    """The same sound with another number of samples per second."""
    count = len(sound) * new_rate // rate
    spectrum = np.fft.rfft(sound)
    fitting = np.zeros(count // 2 + 1, spectrum.dtype)
    both = min(len(spectrum), len(fitting))
    fitting[:both] = spectrum[:both]
    return (np.fft.irfft(fitting, count) * (count / max(1, len(sound)))).astype(np.float32)


def loudness(sound: Samples) -> float:
    """How loud a piece of sound is, in dB: 0 is as loud as it gets, a quiet room is below -60."""
    return float(10 * np.log10(np.square(sound, dtype=np.float64).mean() + 1e-12)) if len(sound) else -120.0


class Highpass:
    """Takes the hum of the mains and the rumble of the desk out of a stream of sound."""

    def __init__(self) -> None:
        self._tail = np.zeros(_TAPS - 1, np.float32)

    def __call__(self, block: Samples) -> Samples:
        whole = np.concatenate([self._tail, block])
        self._tail = whole[-(_TAPS - 1) :]
        return np.convolve(whole, _HIGHPASS, "valid")


def _butterworth(cutoff: float) -> Samples:
    """What a Butterworth high-pass of the second order makes of a single click; it has died away by the end."""
    k = math.tan(math.pi * cutoff / MIC_RATE)
    scale = 1 / (1 + math.sqrt(2) * k + k * k)
    back = (2 * (k * k - 1) * scale, (1 - math.sqrt(2) * k + k * k) * scale)
    answer = [0.0, 0.0]
    for direct in (scale, -2 * scale, scale, *[0.0] * (_TAPS - 3)):
        answer.append(direct - back[0] * answer[-1] - back[1] * answer[-2])
    return np.array(answer[2:], np.float32)


_HIGHPASS = _butterworth(_HUM)
