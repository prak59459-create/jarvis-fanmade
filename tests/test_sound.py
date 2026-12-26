import numpy as np
import pytest

from jarvis.voice.sound import MIC_BLOCK, MIC_RATE, SPEAKER_RATE, Highpass, Samples, loudness, resample


def tone(frequency: float, rate: int = MIC_RATE, seconds: float = 1.0) -> Samples:
    return np.sin(2 * np.pi * frequency * np.arange(int(rate * seconds)) / rate).astype(np.float32)


def test_resampling_keeps_the_sound() -> None:
    sound = resample(tone(440, SPEAKER_RATE), SPEAKER_RATE, MIC_RATE)
    assert len(sound) == MIC_RATE
    assert np.abs(sound - tone(440))[100:-100].max() < 0.01


def test_resampling_leaves_out_what_does_not_fit() -> None:
    assert np.abs(resample(tone(11000, SPEAKER_RATE), SPEAKER_RATE, MIC_RATE)).max() < 0.01


def test_loudness() -> None:
    assert loudness(tone(1000)) == pytest.approx(-3, abs=0.1)
    assert loudness(tone(1000) * 0.01) == pytest.approx(-43, abs=0.1)
    assert loudness(np.zeros(MIC_BLOCK, np.float32)) == loudness(np.zeros(0, np.float32)) == -120


def test_the_highpass_takes_out_the_hum() -> None:
    def left(frequency: float) -> float:
        highpass = Highpass()
        blocks = tone(frequency)[: 30 * MIC_BLOCK].reshape(-1, MIC_BLOCK)
        return loudness(np.concatenate([highpass(block) for block in blocks])[1000:]) + 3

    assert left(50) < -35
    assert left(500) == pytest.approx(-3, abs=0.2)
    assert left(2000) == pytest.approx(0, abs=0.2)
