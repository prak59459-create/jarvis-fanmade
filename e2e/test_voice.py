"""Real spoken conversations: the real program, models, engine and sound devices.

It needs everything `jarvis setup` installs, and a sound card whose output
leads back into its microphone (a virtual cable). What JARVIS says comes back
to its own microphone too, just as it does in a room.

    uv run pytest e2e
"""

import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import AsyncIterator, Callable, Iterator

import numpy as np
import pytest
import sounddevice as sd

from jarvis import config, services
from jarvis.core import instant
from jarvis.core.instant import Work
from jarvis.core.ollama import client
from jarvis.measure import clap
from jarvis.voice.sound import MIC_RATE, Samples

SETTINGS = config.load()
# Not the voice of JARVIS, so that the two can be told apart when listening in.
_USER_VOICE = 2


def ask(url: str, body: object = None, **parameters: object) -> bytes:
    request = urllib.request.Request(
        f"{url}?{urllib.parse.urlencode(parameters)}",
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with direct.open(request, timeout=60) as answer:
        return bytes(answer.read())


def say(text: str) -> None:
    """Says something out loud, in a voice made by VOICEVOX."""
    query = json.loads(ask(f"{SETTINGS.voice.url}/audio_query", {}, text=text, speaker=_USER_VOICE))
    query |= {"outputSamplingRate": 24000, "outputStereo": False}
    sound = ask(f"{SETTINGS.voice.url}/synthesis", query, speaker=_USER_VOICE)
    play(np.frombuffer(sound[44:], np.int16).astype(np.float32) / np.float32(32768), 24000)


def clap_twice() -> None:
    pause = np.zeros(MIC_RATE // 8, np.float32)
    play(np.concatenate([clap(0.5), pause, clap(0.4, seed=2)]), MIC_RATE)


def play(sound: Samples, rate: int) -> None:
    # Sound cards swallow the first and the last tenths of a second. And with less time to spare, a busy
    # computer plays it with gaps.
    edge = np.zeros(rate // 3, np.float32)
    sd.play(np.concatenate([edge, sound, edge]), rate, latency=0.2)
    sd.wait()


@pytest.fixture(autouse=True)
def a_room() -> Iterator[None]:
    """No room is as silent as a virtual cable that nobody uses."""
    noise = np.random.default_rng(0).normal(0, 0.0005, MIC_RATE).astype(np.float32)[:, None]

    def murmur(out: Samples, frames: int, when: object, status: object) -> None:
        out[:] = noise[:frames]

    with sd.OutputStream(MIC_RATE, channels=1, dtype="float32", latency=0.2, callback=murmur):
        yield


@pytest.fixture
async def engine() -> AsyncIterator[None]:
    """VOICEVOX, where no JARVIS has started it: the voice of the user is made by it too."""
    async with client(SETTINGS.voice.url) as http:
        server = services.voicevox(http, SETTINGS.voice.engine_path)
        assert await server.ensure()
        yield
        server.close()


class Program:
    def __init__(self, *arguments: str) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-m", "jarvis", *arguments],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            env={**os.environ, "PYTHONUTF8": "1"},
        )
        self._lines: queue.Queue[str] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.process.stdout
        for line in self.process.stdout:
            print(f"{time.strftime('%X')} {line}", end="", flush=True)
            self._lines.put(line.rstrip("\n"))

    def type(self, text: str) -> None:
        assert self.process.stdin
        self.process.stdin.write(text + "\n")
        self.process.stdin.flush()

    def expect(
        self,
        what: str,
        wanted: Callable[[str], bool],
        seconds: float,
        unwanted: Callable[[str], bool] = lambda line: False,
    ) -> str:
        end = time.monotonic() + seconds
        seen: list[str] = []
        while time.monotonic() < end:
            try:
                seen.append(self._lines.get(timeout=0.2))
            except queue.Empty:
                assert self.process.poll() is None, f"JARVIS ended before {what}"
                continue
            assert not unwanted(seen[-1]), f"{seen[-1]} instead of {what}"
            if wanted(seen[-1]):
                return seen[-1]
        raise AssertionError(f"{what} did not come; instead: {seen}")


@pytest.fixture
def start() -> Iterator[Callable[..., Program]]:
    programs: list[Program] = []

    def begin(*arguments: str) -> Program:
        programs.append(Program(*arguments))
        return programs[-1]

    yield begin
    for program in programs:
        program.process.kill()


def test_a_spoken_conversation(start: Callable[..., Program]) -> None:
    jarvis = start()
    jarvis.expect("the microphone", lambda line: line == "マイク: オン", 180)
    time.sleep(5)  # the greeting, which it must not take for the user

    say("おはよう")
    jarvis.expect("what was heard", lambda line: line == "あなた  おはよう", 15)
    jarvis.expect("the fixed reply", lambda line: line == "JARVIS  おはようございます。", 5)
    time.sleep(4)

    say("富士山の高さを教えて")
    jarvis.expect("the question", lambda line: line.startswith("あなた  富士山の高さ"), 15)
    first = jarvis.expect("the first reply", lambda line: line.startswith("JARVIS  "), 10)
    assert first.removeprefix("JARVIS  ") in instant._STARTING[Work.EXPLAIN]
    jarvis.expect("the answer", lambda line: line.startswith("JARVIS  "), 120)

    # Typing works at the same time as speaking.
    jarvis.type("/stop")
    jarvis.type("ありがとう")
    jarvis.expect("the reply to what was typed", lambda line: line == "JARVIS  どういたしまして。", 10)
    time.sleep(3)

    # On standby it only listens for its name and for claps.
    jarvis.type("")
    jarvis.expect("standby", lambda line: line.startswith("マイク: 待機中"), 5)
    say("今日はとても寒いですね")
    time.sleep(2)
    say("ジャービス、おはよう")
    jarvis.expect("a conversation", lambda line: line == "マイク: オン", 10, lambda line: "寒い" in line)
    jarvis.expect("what was heard", lambda line: line == "あなた  おはよう", 10)
    time.sleep(4)
    jarvis.type("")
    jarvis.expect("standby", lambda line: line.startswith("マイク: 待機中"), 5)
    clap_twice()
    jarvis.expect("the answer to the claps", lambda line: line == f"JARVIS  {instant.CALLED}", 5)
    time.sleep(3)

    # It can be interrupted.
    say("日本の歴史を詳しく説明して")
    jarvis.expect("the question", lambda line: line.startswith("あなた  日本の歴史"), 15)
    jarvis.expect("the first reply", lambda line: line.startswith("JARVIS  "), 10)
    jarvis.expect("the answer", lambda line: line.startswith("JARVIS  "), 120)
    time.sleep(3)
    say("静かにして")
    jarvis.expect("silence", lambda line: line == f"JARVIS  {instant.STOPPED}", 10)

    jarvis.type("/quit")
    assert jarvis.process.wait(timeout=30) == 0


def test_the_microphone_check(engine: None, start: Callable[..., Program]) -> None:
    trial = start("mic")
    trial.expect("the question for its name", lambda line: line.startswith("いつもの場所から"), 60)
    for _ in range(3):
        say("ジャービス")
        time.sleep(1.5)
    trial.expect("the question for claps", lambda line: line.startswith("手を 2 回"), 30)
    for _ in range(3):
        clap_twice()
        time.sleep(1.5)
    trial.expect("the result", lambda line: line == "よく聞こえています。", 60)
    assert trial.process.wait(timeout=30) == 0
