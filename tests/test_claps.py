"""The clap detector with made-up claps."""

import numpy as np
import pytest

from jarvis.measure import clap
from jarvis.voice.claps import ClapDetector
from jarvis.voice.sound import MIC_BLOCK, MIC_RATE, Samples


def click(loud: float) -> Samples:
    """A key or a switch: over before a clap has really begun."""
    sound = np.zeros(200, np.float32)
    sound[:6] = np.array([1, -0.8, 0.5, -0.3, 0.2, -0.1]) * loud
    return sound


def room(seconds: float, *sounds: tuple[float, Samples], noise: float = 0.0005) -> Samples:
    heard = np.random.default_rng(9).normal(0, noise, int(seconds * MIC_RATE)).astype(np.float32)
    for second, sound in sounds:
        at = int(second * MIC_RATE)
        heard[at : at + len(sound)] += sound
    return heard


def when(sound: Samples, weakest: float = -26) -> list[float]:
    """The seconds at which two claps were noticed."""
    detector = ClapDetector(weakest)
    ends = range(MIC_BLOCK, len(sound) + 1, MIC_BLOCK)
    return [end / MIC_RATE for end in ends if detector.feed(sound[end - MIC_BLOCK : end])]


@pytest.mark.parametrize("pace", [0.2, 0.4, 0.7])
@pytest.mark.parametrize("at", [1.0, 1.007, 1.019])
def test_two_claps(pace: float, at: float) -> None:
    found = when(room(3, (at, clap(0.5)), (at + pace, clap(0.4, seed=2))))
    assert len(found) == 1
    # They have to be over, but then there is no more waiting.
    assert found[0] == pytest.approx(at + pace + 0.47, abs=0.04)


def test_two_times_two_claps() -> None:
    twice = [(at, clap(0.5)) for at in (1.0, 1.4, 3.0, 3.4)]
    assert len(when(room(5, *twice))) == 2


@pytest.mark.parametrize(
    ("what", "sounds"),
    [
        ("one", [(1.0, clap(0.5))]),
        ("three", [(1.0, clap(0.5)), (1.4, clap(0.5, 2)), (1.8, clap(0.5))]),
        ("applause", [(1 + k * 0.22, clap(0.5, k)) for k in range(12)]),
        ("too slow", [(1.0, clap(0.5)), (2.1, clap(0.5, 2))]),
        ("too fast", [(1.0, clap(0.5)), (1.1, clap(0.5, 2))]),
        ("near and far", [(1.0, clap(0.9)), (1.4, clap(0.12, 2))]),
        ("clicks", [(1.0, click(0.5)), (1.3, click(0.5))]),
        ("too quiet", [(1.0, clap(0.03)), (1.4, clap(0.03, 2))]),
    ],
)
def test_no_two_claps(what: str, sounds: list[tuple[float, Samples]]) -> None:
    assert when(room(5, *sounds)) == []


def test_how_loud_a_clap_has_to_be_can_be_chosen() -> None:
    quiet = room(3, (1.0, clap(0.05)), (1.4, clap(0.05, 2)), noise=0.0001)
    assert when(quiet) == []
    assert len(when(quiet, weakest=-45)) == 1
