"""The voice of JARVIS comes, goes and comes back with VOICEVOX."""

import asyncio
import json
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from conftest import CUT, StubServer
from test_tts import SPEAKERS, wav

from jarvis.config import Config, VoiceConfig
from jarvis.core.events import Aside, Event, EventBus, Problem
from jarvis.voice import mouth as mouths
from jarvis.voice import tts
from jarvis.voice.mouth import Studio
from jarvis.voice.reference import Reference
from jarvis.voice.sound import Samples
from jarvis.voice.tts import VoiceError


class Loudspeaker:
    """Notes down how often it has played something."""

    played = 0
    missing = False

    def __init__(self, device: str, reference: Reference) -> None:
        if self.missing:
            raise OSError("PortAudio library not found")

    async def play(self, samples: Samples) -> None:
        type(self).played += 1

    def stop(self) -> None:
        pass

    def turn(self, volume: float) -> None:
        pass

    def close(self) -> None:
        pass


@pytest.fixture(autouse=True)
def soon(monkeypatch: pytest.MonkeyPatch) -> None:
    audio = ModuleType("jarvis.voice.audio")
    audio.Loudspeaker = Loudspeaker  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "jarvis.voice.audio", audio)
    monkeypatch.setattr(Loudspeaker, "played", 0)
    monkeypatch.setattr(Loudspeaker, "missing", False)
    monkeypatch.setattr(mouths, "_TRY_AGAIN", 0.02)
    for name, seconds in {"_LOOK": 0.02, "_ASK": 0.05, "_ASK_AGAIN": 0.05}.items():
        monkeypatch.setattr("jarvis.server." + name, seconds)
    monkeypatch.setattr("jarvis.server._PAUSES", (0.01,))


class Engine:
    """VOICEVOX, which can be gone and there again. JARVIS can't start it here."""

    def __init__(self, stub: StubServer) -> None:
        self.stub = stub
        self.there = True
        stub.routes |= {
            "GET /version": self._if_there(lambda query: "0.26.2"),
            "GET /speakers": self._if_there(lambda query: json.dumps(SPEAKERS).encode()),
            "POST /initialize_speaker": self._if_there(lambda query: {}),
            "POST /audio_query": self._if_there(lambda query: {"speedScale": 1.0}),
            "POST /synthesis": self._if_there(lambda query: wav()),
        }

    def _if_there(self, answer: Callable[[Any], Any]) -> Callable[[Any], Any]:
        return lambda query: answer(query) if self.there else [CUT]


@pytest.fixture
def engine(stub: StubServer, monkeypatch: pytest.MonkeyPatch) -> Engine:
    monkeypatch.setattr("jarvis.services.voicevox_program", lambda config: None)
    return Engine(stub)


class Played:
    """A studio that is at work, and what the user gets to see of it."""

    def __init__(self, url: str) -> None:
        self.events: list[Event] = []
        bus = EventBus()
        bus.subscribe(self.events.append)
        self.studio = Studio(Config(voice=VoiceConfig(url=url)), Reference(), bus)
        self.mouth = self.studio.mouth

    @property
    def problems(self) -> list[str]:
        return [event.text for event in self.events if isinstance(event, Problem)]

    @property
    def news(self) -> list[str]:
        return [event.text for event in self.events if isinstance(event, Aside)]

    async def say(self, *sentences: str) -> None:
        reply = self.mouth.open(urgent=True)
        for sentence in sentences:
            reply.feed(sentence)
        reply.close()
        async with asyncio.timeout(5):
            while not self.mouth.idle:
                await asyncio.sleep(0.005)


@asynccontextmanager
async def at_work(url: str) -> AsyncIterator[Played]:
    played = Played(url)
    async with AsyncExitStack() as at_end:
        await played.studio.open(at_end, ["はい。"])
        jobs = [asyncio.create_task(work()) for work in (played.studio.keep_up, played.studio.read)]
        try:
            yield played
        finally:
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)


async def until(so: Callable[[], object]) -> None:
    async with asyncio.timeout(5):
        while not so():
            await asyncio.sleep(0.005)


async def test_jarvis_speaks(engine: Engine, home: Path) -> None:
    async with at_work(engine.stub.url) as played:
        await played.say("一。", "二。")
        assert Loudspeaker.played == 2
        assert not played.events[2:] and not played.problems


async def test_the_voice_may_come_later(engine: Engine, home: Path) -> None:
    """Right after Windows has started, VOICEVOX may take too long."""
    engine.there = False
    async with at_work(engine.stub.url) as played:
        (problem,) = played.problems
        assert problem.startswith("VOICEVOX が入っていません。声は出さず、文字だけで答えます。")
        await played.say("聞こえない。")
        assert Loudspeaker.played == 0
        engine.there = True
        await until(lambda: played.mouth.speaker)
        await played.say("聞こえる。")
        assert Loudspeaker.played == 1
        assert played.news == ["声が出るようになりました。"]


async def test_a_sentence_waits_for_voicevox(
    engine: Engine, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("jarvis.server._MANY", 1000)
    async with at_work(engine.stub.url) as played:
        await played.say("一。")
        engine.there = False
        saying = asyncio.create_task(played.say("二。", "三。"))
        await asyncio.sleep(0.1)
        assert Loudspeaker.played == 1
        engine.there = True
        await saying
        assert Loudspeaker.played == 3
        assert not played.problems


async def test_nobody_waits_for_ever(engine: Engine, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tts, "_COMES_BACK", 0.3)
    async with at_work(engine.stub.url) as played:
        engine.there = False
        loop = asyncio.get_running_loop()
        began = loop.time()
        await played.say("一。", "二。", "三。", "四。", "五。")
        # Only the first sentence has waited.
        assert 0.3 < loop.time() - began < 1
        (problem,) = played.problems
        assert problem.startswith("VOICEVOX が止まったまま、起動し直せません。")
        engine.there = True
        await until(lambda: not played.studio._voice._gone)
        await played.say("六。")
        assert Loudspeaker.played == 1


async def test_what_was_to_be_said_is_not_told_with_the_mistake(
    engine: Engine, home: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async with at_work(engine.stub.url) as played:
        engine.stub.routes["POST /audio_query"] = lambda query: (500, {"detail": "out of memory"})
        await played.say("secret", "secret")
        assert played.problems == ['声を出せません: /audio_query: 500 {"detail": "out of memory"}']
        assert "secret" not in caplog.text


async def test_what_can_not_work_is_told_once(
    engine: Engine, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Loudspeaker, "missing", True)
    async with at_work(engine.stub.url) as played:
        await asyncio.sleep(0.2)
        assert played.problems == ["声を出せないので、文字だけで答えます: PortAudio library not found"]
        with pytest.raises(VoiceError, match="いまは声を出せません"):
            await played.studio.sample(VoiceConfig())
        monkeypatch.setattr(Loudspeaker, "missing", False)
        await until(lambda: played.mouth.speaker)


async def test_another_voice_can_be_heard_before_it_is_chosen(engine: Engine, home: Path) -> None:
    async with at_work(engine.stub.url) as played:
        await played.studio.sample(VoiceConfig(speaker="四国めたん"))
        await until(lambda: Loudspeaker.played)
        asked = [query for path, query in engine.stub.requests if path == "/audio_query"]
        assert "speaker=2" in asked[-1]
