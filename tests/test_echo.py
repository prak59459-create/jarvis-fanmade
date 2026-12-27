"""The echo canceller in a made-up room: JARVIS is hissing noise, the user is a tone."""

import numpy as np
import pytest

from jarvis.voice.echo import EchoCanceller, likeness
from jarvis.voice.sound import MIC_BLOCK, MIC_RATE, Samples, loudness

SILENCE = np.zeros(MIC_BLOCK, np.float32)


def jarvis(seconds: float) -> Samples:
    """Something that is loud and quiet by turns, like speech."""
    count = int(seconds * MIC_RATE) // MIC_BLOCK * MIC_BLOCK
    noise = np.random.default_rng(1).normal(0, 0.1, count)
    return (noise * (np.sin(2 * np.pi * 3 * np.arange(count) / MIC_RATE) > -0.3)).astype(np.float32)


def heard(sound: Samples, late: float) -> Samples:
    """What comes back from the walls."""
    time = np.arange(int(0.1 * MIC_RATE)) / MIC_RATE
    room = np.random.default_rng(2).normal(0, 0.05, len(time)) * np.exp(-time / 0.02)
    room[0] = 0.4
    delayed = np.concatenate([np.zeros(int(late * MIC_RATE)), sound])
    noise = np.random.default_rng(3).normal(0, 0.0003, len(sound))
    return (np.convolve(delayed, room)[: len(sound)] + noise).astype(np.float32)


def through(echo: EchoCanceller, near: Samples, far: Samples) -> tuple[Samples, Samples]:
    pairs = [
        echo(near[at : at + MIC_BLOCK], far[at : at + MIC_BLOCK]) for at in range(0, len(near), MIC_BLOCK)
    ]
    return np.concatenate([a for a, _ in pairs]), np.concatenate([b for _, b in pairs])


def test_jarvis_does_not_hear_itself() -> None:
    far = jarvis(5)
    near = heard(far, 0.02)
    echo = EchoCanceller()
    clear, voice = through(echo, near, far)
    end = slice(-2 * MIC_RATE, None)
    assert loudness(near[end]) - loudness(clear[end]) > 20
    assert loudness(near[end]) - loudness(voice[end]) > 30
    assert echo.reduction > 20


def test_the_user_stays() -> None:
    far = jarvis(6)
    user = (0.03 * np.sin(2 * np.pi * 700 * np.arange(len(far)) / MIC_RATE)).astype(np.float32)
    user[: 4 * MIC_RATE] = 0
    clear, voice = through(EchoCanceller(), heard(far, 0.02) + user, far)
    end = slice(-MIC_RATE, None)
    assert loudness(clear[end]) == pytest.approx(loudness(user[end]), abs=1.5)
    assert loudness(voice[end]) > loudness(user[end]) - 12


@pytest.mark.parametrize(("seconds", "believed"), [(2.2, False), (3.2, True)])
def test_nobody_else_is_believed_before_the_greeting_is_over(seconds: float, believed: bool) -> None:
    count = int(seconds * MIC_RATE) // MIC_BLOCK * MIC_BLOCK
    far = np.random.default_rng(1).normal(0, 0.1, count).astype(np.float32)
    user = (0.1 * np.sin(2 * np.pi * 700 * np.arange(count) / MIC_RATE)).astype(np.float32)
    user[: -MIC_RATE // 5] = 0
    _, voice = through(EchoCanceller(), heard(far, 0.02) + user, far)
    assert voice.any() == believed


def test_likeness() -> None:
    played = jarvis(2)
    somebody = np.random.default_rng(4).normal(0, 0.1, len(played)).astype(np.float32)
    somebody *= np.sin(2 * np.pi * 4.3 * np.arange(len(played)) / MIC_RATE) > 0
    echo = heard(played, 0.08)
    assert likeness(echo, played) > 0.8
    assert likeness(somebody, played) < 0.3
    # Both at once
    assert likeness(echo * 0.1 + somebody, played) < 0.6
    assert likeness(np.zeros_like(played), played) == 0
    assert likeness(played[:100], played[:100]) == 0


def test_nothing_is_changed_while_jarvis_is_silent() -> None:
    echo = EchoCanceller()
    through(echo, heard(jarvis(2), 0.02), jarvis(2))
    user = jarvis(2)
    through(echo, user, np.zeros_like(user))
    clear, voice = echo(user[:MIC_BLOCK], SILENCE)
    assert (clear == user[:MIC_BLOCK]).all()
    assert (voice == user[:MIC_BLOCK]).all()


def test_a_late_echo_is_found() -> None:
    found: list[int] = []
    far = jarvis(4)
    through(EchoCanceller(found.append), heard(far, 0.3), far)
    # It is moved to where the filter can deal with it, and has to come after the sound.
    assert found
    assert 0.27 <= found[0] / MIC_RATE < 0.3


def test_an_echo_in_time_is_left_alone() -> None:
    found: list[int] = []
    far = jarvis(4)
    through(EchoCanceller(found.append), heard(far, 0.05), far)
    assert found == []


def test_without_a_loudspeaker_there_is_nothing_to_find() -> None:
    found: list[int] = []
    far = jarvis(4)
    noise = np.random.default_rng(5).normal(0, 0.001, len(far)).astype(np.float32)
    clear, _ = through(EchoCanceller(found.append), noise, far)
    assert found == []
    assert loudness(clear) == pytest.approx(loudness(noise), abs=1)
