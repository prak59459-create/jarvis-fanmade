"""The sounds with which JARVIS calls the user. They are made here, so that nobody has to be asked for them."""

import io
import wave
from functools import cache

import numpy as np

from ..core.calls import Tone
from .sound import SPEAKER_RATE, Samples

# The notes in Hz, when each begins and how long it takes to fade, in seconds.
_NOTES = {
    Tone.NOTE: ((659.3, 0.0, 0.25), (987.8, 0.13, 0.4)),
    Tone.TIMER: tuple(
        (pitch, at + again, 0.16)
        for again in (0.0, 0.6)
        for pitch, at in ((880.0, 0.0), (1108.7, 0.12), (1318.5, 0.24))
    ),
    Tone.ALARM: ((523.3, 0.0, 0.5), (659.3, 0.2, 0.5), (784.0, 0.4, 0.5), (1046.5, 0.6, 0.9)),
}
# How long one of them is, with the pause before the next
_LENGTHS = {Tone.NOTE: 0.75, Tone.TIMER: 2.0, Tone.ALARM: 2.4}
# What sounds together with each note, as a bell of wood has it: how much higher, how loud, how much shorter
_PARTIALS = ((1.0, 1.0, 1.0), (2.0, 0.3, 0.6), (3.0, 0.12, 0.35))
_LOUD = 0.4
# It swells in this time. What begins at once clicks, and might be taken for clapping.
_SWELL = 0.03


@cache
def chime(tone: Tone) -> Samples:
    """One round of it, with the pause that belongs to it."""
    sound = np.zeros(round(_LENGTHS[tone] * SPEAKER_RATE))
    for pitch, begins, fades in _NOTES[tone]:
        begin = round(begins * SPEAKER_RATE)
        time = np.arange(len(sound) - begin) / SPEAKER_RATE
        swell = np.minimum(1.0, time / _SWELL)
        for higher, loud, shorter in _PARTIALS:
            sound[begin:] += (
                loud * swell * np.exp(-time / (fades * shorter)) * np.sin(2 * np.pi * pitch * higher * time)
            )
    whole: Samples = (sound * (_LOUD / np.abs(sound).max())).astype(np.float32)
    return whole


def as_wav(sound: Samples) -> bytes:
    """The same as a file, for whatever can only play files."""
    file = io.BytesIO()
    with wave.open(file, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SPEAKER_RATE)
        out.writeframes((np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())
    return file.getvalue()
