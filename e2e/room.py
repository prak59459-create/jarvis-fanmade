"""A room with a user in it, for real spoken conversations: the real program, models, engine and sound devices.

They need everything the setup installs, and a sound card whose output leads
back into its microphone (a virtual cable). What JARVIS says comes back to its
own microphone too, just as it does in a real room.

    uv run pytest e2e
"""

import json
import urllib.parse
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager

import numpy as np
import sounddevice as sd

from jarvis import config
from jarvis.measure import clap
from jarvis.voice.sound import MIC_RATE, Samples

_VOICEVOX = config.load().voice.url
# Not the voice of JARVIS, so that the two can be told apart when listening in.
_USER_VOICE = 2


def say(text: str) -> None:
    """Says something out loud, in a voice made by VOICEVOX."""
    play(voice(text), 24000)


def voice(text: str, rate: int = 24000) -> Samples:
    query = json.loads(_ask("/audio_query", {}, text=text, speaker=_USER_VOICE))
    query |= {"outputSamplingRate": rate, "outputStereo": False}
    sound = _ask("/synthesis", query, speaker=_USER_VOICE)
    return np.frombuffer(sound[44:], np.int16).astype(np.float32) / np.float32(32768)


def clap_twice() -> None:
    pause = np.zeros(MIC_RATE // 8, np.float32)
    play(np.concatenate([clap(0.5), pause, clap(0.4, seed=2)]), MIC_RATE)


def play(sound: Samples, rate: int) -> None:
    # Sound cards swallow the first and the last tenths of a second. And with less time to spare, a busy
    # computer plays it with gaps.
    edge = np.zeros(rate // 3, np.float32)
    sd.play(np.concatenate([edge, sound, edge]), rate, latency=0.2)
    sd.wait()


@contextmanager
def murmur() -> Iterator[None]:
    """No room is as silent as a virtual cable that nobody uses."""
    noise = np.random.default_rng(0).normal(0, 0.0005, MIC_RATE).astype(np.float32)[:, None]

    def fill(out: Samples, frames: int, when: object, status: object) -> None:
        out[:] = noise[:frames]

    with sd.OutputStream(MIC_RATE, channels=1, dtype="float32", latency=0.2, callback=fill):
        yield


def _ask(path: str, body: object, **parameters: object) -> bytes:
    request = urllib.request.Request(
        f"{_VOICEVOX}{path}?{urllib.parse.urlencode(parameters)}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with direct.open(request, timeout=60) as answer:
        return bytes(answer.read())
