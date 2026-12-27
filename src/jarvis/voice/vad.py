"""Finds where an utterance begins and ends in the sound of the microphone."""

import math
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import sherpa_onnx

from .sound import MIC_BLOCK, MIC_RATE, Highpass, Samples

_FRAME = MIC_BLOCK / MIC_RATE
# The detector reports silence only once it has lasted this long.
_VAD_DELAY = 0.1
# The model looks at the end of the previous block too.
_CONTEXT = 64
_MOSTLY_LOUD = 0.25
# For so many blocks after it, what is heard may still be the name in an echoing room.
_NAME_FADES = round(0.15 / _FRAME)


class SileroVad:
    """Tells speech from everything else, one block of 32 ms at a time."""

    def __init__(self, model: Path, sensitivity: float) -> None:
        silero = sherpa_onnx.SileroVadModelConfig(
            model=str(model),
            threshold=1 - sensitivity,
            min_silence_duration=_VAD_DELAY,
            min_speech_duration=_VAD_DELAY,
            window_size=MIC_BLOCK,
        )
        self._vad = sherpa_onnx.VadModel.create(
            sherpa_onnx.VadModelConfig(silero_vad=silero, sample_rate=MIC_RATE, num_threads=1)
        )
        self._tail = np.zeros(_CONTEXT, np.float32)

    def __call__(self, block: Samples) -> bool:
        window = np.concatenate([self._tail, block])
        self._tail = window[-_CONTEXT:]
        return bool(self._vad.is_speech(window))


@dataclass(frozen=True)
class Began:
    """The user started to talk."""


@dataclass(frozen=True)
class Paused:
    """The user has been silent for a moment. This may be the whole utterance, so it can be read already."""

    sound: Samples


@dataclass(frozen=True)
class Resumed:
    """The user went on talking, so what was read at the pause is not all of it."""


@dataclass(frozen=True)
class Ended:
    """The utterance is over. `silence` is how long ago the user stopped, in seconds; `faint` as below."""

    sound: Samples
    silence: float
    faint: bool = False


type Signal = Began | Paused | Resumed | Ended


class Endpointer:
    """Cuts the sound into utterances.

    `feed` takes each block twice: `clear` is what gets read, and `voice` is
    what tells whether somebody talks. They only differ while JARVIS talks too.
    """

    def __init__(
        self,
        is_speech: Callable[[Samples], bool],
        *,
        end_silence: float,
        pause: float = 0.25,
        lead_in: float = 0.5,
        longest: float = 25.0,
    ) -> None:
        self.levels = Levels()
        self._is_speech = is_speech
        self._end_silence = end_silence
        self._pause = min(pause, end_silence)
        self._longest = longest
        self._before: deque[Samples] = deque(maxlen=round(lead_in / _FRAME))
        self._blocks: list[Samples] = []
        self._silence = 0.0
        self._paused = False
        self._patience = end_silence
        # How many blocks sounded like speech, and how many of them were as loud as the user. The first ones
        # do not count if they still belong to the name.
        self._talk = self._loud = self._uncounted = 0
        # For so many blocks the name goes on.
        self._name_goes_on = 0

    @property
    def in_speech(self) -> bool:
        return bool(self._blocks)

    @property
    def talking(self) -> bool:
        """Whether somebody talks right now, and does not only pause."""
        return self.in_speech and not self._silence

    @property
    def faint(self) -> bool:
        """Whether this is too quiet to be the user, apart from a loud word here and there."""
        return self._loud <= _MOSTLY_LOUD * self._talk

    @property
    def length(self) -> float:
        """For how many seconds somebody has been talking."""
        return len(self._blocks) * _FRAME

    def last(self, seconds: float) -> Samples:
        """The end of what has been said so far."""
        return np.concatenate(self._end_of_it(seconds))

    def keep_behind_the_name(self, seconds: float) -> None:
        """The name was over so long ago, or will be; it is faint until the user goes on.

        What came before is forgotten.
        """
        self._blocks = self._end_of_it(seconds)
        self._name_goes_on = max(0, round(-seconds / _FRAME))
        self._uncounted = _NAME_FADES
        self._talk, self._loud = self.levels.count(len(self._blocks) - _NAME_FADES)

    def _end_of_it(self, seconds: float) -> list[Samples]:
        return self._blocks[-max(1, round(seconds / _FRAME)) :]

    def wait_longer(self, silence: float) -> None:
        """The utterance does not sound finished: only a longer silence ends it, unless more follows."""
        self._patience = max(self._patience, silence)

    def wait_no_longer(self) -> None:
        """The utterance is complete, unless more follows right now."""
        self._patience = 0.0

    def reset(self) -> None:
        self._before.clear()
        self._blocks = []
        self._silence, self._paused, self._patience = 0.0, False, self._end_silence
        self._talk = self._loud = self._uncounted = self._name_goes_on = 0

    def feed(self, clear: Samples, voice: Samples | None = None) -> Signal | None:
        speech = self._is_speech(clear if voice is None else voice)
        self.levels.note(clear, speech)
        loud = speech and self.levels.now >= self.levels.begins
        speech = speech and self.levels.now >= self.levels.goes_on
        if speech and (loud or self._blocks) and len(self._blocks) >= self._uncounted:
            self._talk += 1
            self._loud += loud
        if not self._blocks:
            self._before.append(clear)
            if not loud:
                return None
            # The first sounds came before the detector was sure, so they are taken along.
            self._blocks = list(self._before)
            self._before.clear()
            return Began()
        if self._name_goes_on:
            self._name_goes_on -= 1
            self._blocks.clear()
        self._blocks.append(clear)
        if speech:
            resumed = self._paused
            self._silence, self._paused, self._patience = 0.0, False, self._end_silence
            if len(self._blocks) * _FRAME >= self._longest:
                return self._end()
            return Resumed() if resumed else None
        self._silence = self._silence + _FRAME if self._silence else _VAD_DELAY
        if self._silence >= self._patience:
            return self._end()
        if self._silence >= self._pause and not self._paused:
            self._paused = True
            return Paused(np.concatenate(self._blocks))
        return None

    def _end(self) -> Ended:
        ended = Ended(np.concatenate(self._blocks), self._silence, self.faint)
        self.reset()
        return ended


class Levels:
    """Tells the user from a television or from other people, by how loud they are.

    Whoever talks goes up and down, often by more than there is between two of
    them. So this looks at how loud somebody gets. And it has to be careful:
    those who have been talking before the call may well include the user, who
    calls JARVIS in a louder voice. Only a television never stops.
    """

    _MEMORY = round(12 / _FRAME)
    # Whoever talked for less than this in all that time is no background.
    _ENOUGH = round(2 / _FRAME)
    # The average over a quarter of a second: single syllables say little.
    _TOGETHER = 8
    # How loud somebody gets: this share of the time they are quieter.
    _LOUD = 0.8
    # The user has to be so many dB louder than the others to be told from them, or than a television.
    _APART, _APART_FROM_TV = 12.0, 6.0
    # So much quieter than their call the user may begin to talk, and even more if they are still so much
    # louder than the others. If there is a television that is hardly quieter, the line is drawn half way.
    _QUIETER, _AT_MOST, _CLEARLY_LOUDER = 10.0, 15.0, 6.0
    # They may go on more quietly, as long as they are this much louder than the others.
    _FADING, _STILL_LOUDER = 3.0, 1.0
    # How much louder than the television somebody is taken to be who has clapped, and for how long they
    # may take to say something. If nobody that loud says anything, it was a wrong guess.
    _LOUDER = 3.0
    _PATIENCE = round(6 / _FRAME)
    # Nobody who talks to JARVIS does so for this much of so long a time.
    _ENDLESS, _ENDLESS_FOR = 0.65, round(30 / _FRAME)

    def __init__(self) -> None:
        self.now = -math.inf
        # What is quieter than these, in dB, does not come from the user.
        self.begins = self.goes_on = -math.inf
        self._highpass = Highpass()
        self._power: deque[float] = deque(maxlen=self._TOGETHER)
        # How loud it was whenever somebody talked; None for the rest of the time.
        self._past: deque[float | None] = deque(maxlen=self._ENDLESS_FOR)
        # For how many blocks the limits hold if nobody is above them; None once somebody was.
        self._provisional: int | None = None

    @property
    def endless(self) -> bool:
        """Whether there has been talk almost all the time, as loud as the user's: a television, or a visitor."""
        return self.count(self._ENDLESS_FOR)[0] > self._ENDLESS * self._ENDLESS_FOR

    def count(self, blocks: int) -> tuple[int, int]:
        """In how many of the last blocks somebody talked, and in how many as loud as it takes to begin."""
        talk = _talk(list(self._past)[-blocks:]) if blocks > 0 else []
        return sum(level >= self.goes_on for level in talk), sum(level >= self.begins for level in talk)

    def note(self, block: Samples, speech: bool) -> None:
        self._power.append(float(np.square(self._highpass(block)).mean()))
        self.now = 10 * math.log10(sum(self._power) / len(self._power) + 1e-12)
        self._past.append(self.now if speech else None)
        if self._provisional is not None:
            self._provisional -= 1
            if speech and self.now >= self.begins:
                self._provisional = None
            elif not self._provisional:
                self.welcome_everybody()

    def stands_out(self, seconds: float) -> bool:
        """Whether whoever has talked in the last seconds is clearly louder than somebody before them."""
        user, others, _ = self._voices(seconds)
        return user is not None and others is not None and user - others > self._APART_FROM_TV

    def _voices(self, seconds: float) -> tuple[float | None, float | None, bool]:
        """How loud the talk was in the last seconds, and how loud before; None if there was none.

        And whether what came before was a television.
        """
        past = list(self._past)
        before = past[: len(past) - round(seconds / _FRAME)]
        call, talk = _talk(past[len(before) :]), _talk(before[-self._MEMORY :])
        return (
            float(np.quantile(call, self._LOUD)) if call else None,
            float(np.quantile(talk, self._LOUD)) if len(talk) >= self._ENOUGH else None,
            len(_talk(before)) > self._ENDLESS * self._ENDLESS_FOR,
        )

    def single_out(self, seconds: float = 0.0) -> None:
        """Somebody has just called JARVIS, and from now on only they are listened to.

        By their name, `seconds` is how long that took, and it tells how loud they talk. If they have
        clapped, they are taken to be louder than the television. When nobody else has talked there is
        nobody to tell them from, and they are heard from further away too.
        """
        self.welcome_everybody()
        user, others, television = self._voices(seconds)
        if others is None:
            return
        if user is not None:
            apart = user - others
            if apart > (self._APART_FROM_TV if television else self._APART):
                quieter = max(apart / 2 if television else self._QUIETER, apart - self._CLEARLY_LOUDER)
                self.begins = user - min(quieter, self._AT_MOST)
                self.goes_on = min(others + self._STILL_LOUDER, self.begins - self._FADING)
        elif television and not seconds:
            self.begins, self.goes_on = others + self._LOUDER, others + self._STILL_LOUDER
            self._provisional = self._PATIENCE

    def welcome_everybody(self) -> None:
        self.begins = self.goes_on = -math.inf
        self._provisional = None


def _talk(levels: list[float | None]) -> list[float]:
    return [level for level in levels if level is not None]
