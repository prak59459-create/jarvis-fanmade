"""`jarvis mic` with a microphone that hears made-up sounds."""

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path

import numpy as np
import pytest

from jarvis.config import MicConfig
from jarvis.hearing import Trial
from jarvis.measure import clap
from jarvis.tell import OnTerminal
from jarvis.voice.sound import MIC_BLOCK, MIC_RATE, SPEAKER_RATE, AudioError, Samples, resample
from jarvis.voice.stt import Transcript
from jarvis.voice.tts import _wav


def noise(seconds: float, loud: float = 0.0005) -> Samples:
    return np.random.default_rng(1).normal(0, loud, int(seconds * MIC_RATE)).astype(np.float32)


def trial(sound: Samples, *texts: str, far: Samples | None = None, config: MicConfig | None = None) -> Trial:
    async def frames() -> AsyncGenerator[tuple[Samples, Samples]]:
        silence = np.zeros(MIC_BLOCK, np.float32)
        for at in range(0, len(sound) - MIC_BLOCK, MIC_BLOCK):
            await asyncio.sleep(0)
            yield sound[at : at + MIC_BLOCK], silence if far is None else far[at : at + MIC_BLOCK]
        while True:
            yield silence, silence

    left = list(texts)
    return Trial(
        config or MicConfig(),
        frames(),
        lambda sound: Transcript(left.pop(0)),
        lambda block: float(np.abs(block).max()) > 0.02,
        OnTerminal(),
    )


async def test_how_noisy_it_is() -> None:
    quiet = await trial(noise(4)).silence()
    assert quiet.ok
    assert quiet.detail == "-66 dB"
    assert not (await trial(noise(4, loud=0.02)).silence()).ok


async def test_a_microphone_that_is_switched_off() -> None:
    dead = trial(np.zeros(1, np.float32))
    # It may as well be one that takes the noise away.
    quiet = await dead.silence()
    assert (quiet.ok, quiet.detail, dead.deaf) == (True, "無音", False)
    assert "ミュート" in (await dead.name()).advice
    assert dead.deaf


async def test_a_microphone_that_takes_the_noise_away() -> None:
    call = np.concatenate([noise(1, loud=0.1), np.zeros(MIC_RATE, np.float32)])
    asked = trial(np.concatenate([np.zeros(5 * MIC_RATE, np.float32), *[call] * 3]), *["ジャービス"] * 3)
    await asked.silence()
    assert (await asked.name()).ok
    assert not asked.deaf


async def test_calling_it(capsys: pytest.CaptureFixture[str]) -> None:
    call = np.concatenate([noise(1, loud=0.1), noise(1)])
    asked = trial(
        np.concatenate([noise(3.5), *[call] * 4]), "ジャービス", "サービス業", "ジャービス", "ジャービス"
    )
    await asked.silence()
    found = await asked.name()
    assert found.ok
    assert found.detail == "3 回聞き取れました（まわりの音より 46 dB 大きい声）"
    assert "「サービス業」" in capsys.readouterr().out


async def test_nobody_calls() -> None:
    found = await trial(noise(31)).name()
    assert (found.ok, found.detail) == (False, "0 回聞き取れました")


async def test_clapping() -> None:
    twice = np.concatenate([clap(0.5), noise(0.1), clap(0.4, seed=2), noise(1.5)])
    assert (await trial(np.concatenate([noise(1), *[twice] * 3])).claps()).ok
    assert (await trial(np.concatenate([noise(1), twice, noise(1)])).claps()).detail == "1 回聞き取れました"
    assert not (await trial(noise(1), config=MicConfig(claps=False)).claps()).needed


async def test_its_own_voice(home: Path) -> None:
    async def play(sound: Samples) -> None:
        await asyncio.sleep(0)

    missing = await trial(noise(1)).own_voice(play, lambda late: None)
    assert (missing.ok, missing.needed) == (False, False)

    folder = home / "data" / "voice"
    folder.mkdir(parents=True)
    talk = resample(noise(4, loud=0.1) * np.sin(np.arange(4 * MIC_RATE) / 1500) ** 2, MIC_RATE, SPEAKER_RATE)
    (folder / "a.wav").write_bytes(_wav(talk.astype(np.float32)))
    # 3 seconds of silence, and then its voice.
    far = np.concatenate([np.zeros(3 * MIC_RATE, np.float32), resample(talk, SPEAKER_RATE, MIC_RATE)])
    quiet = noise(7)[: len(far)]
    echo = np.concatenate([np.zeros(300, np.float32), far])[: len(far)] * 0.5

    async def forever(sound: Samples) -> None:
        await asyncio.sleep(60)

    loudspeaker, headphones = trial(echo + quiet, far=far), trial(quiet, far=far)
    await loudspeaker.silence()
    heard = await loudspeaker.own_voice(forever, lambda late: None)
    assert heard.ok
    assert int(heard.detail.split()[0]) > 15
    await headphones.silence()
    unheard = await headphones.own_voice(forever, lambda late: None)
    assert (unheard.ok, unheard.detail) == (True, "JARVIS の声はマイクに入っていません")

    async def broken(sound: Samples) -> None:
        raise AudioError("スピーカーが応答しません。")

    assert not (await trial(noise(5)).own_voice(broken, lambda late: None)).ok
