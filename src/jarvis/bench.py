"""`jarvis bench`: measures how fast JARVIS is on this computer and what it takes up.

The figures decide which models fit; they are written to data/bench as well.
"""

import asyncio
import time
from collections.abc import AsyncGenerator, Callable, Iterator
from contextlib import AsyncExitStack, aclosing, contextmanager
from typing import Any

import numpy as np
import psutil

from . import config as settings
from . import downloads, services, system, team
from .config import Config
from .core import instant
from .core.cloud import plainly
from .core.conversation import Turn
from .core.core import Core
from .core.events import EventBus
from .core.expert import Assignment, Expert, LocalExpert
from .core.model import ModelError
from .core.ollama import OllamaModel, client
from .core.pool import CloudExpert, Pool
from .core.quick import QuickAI
from .core.router import Job, Route
from .measure import Peak, Report, clap, first_and_whole, timed, unload
from .voice.listener import Listener, Mode
from .voice.sound import MIC_BLOCK, MIC_RATE, SPEAKER_RATE, Samples, resample
from .voice.speaker import Speaker
from .voice.tts import VoiceError, Voicevox

_SMALL_TALK = (
    "今日は寒いね",
    "お腹すいたな",
    "なんか暇だなあ",
    "いい天気だね",
    "やっと仕事が終わったよ",
    "雨が降ってきた",
    "新しい靴を買ったんだ",
    "明日から旅行なんだ",
)
_FIXED = ("おはよう", "ありがとう", "お疲れさま")
_QUESTIONS = ("富士山の高さを教えて", "眠れないときはどうしたらいい", "虹が見えるのはどうして")
_LOOK_UP = "今日の東京の天気を教えて"
_LONG_QUESTION = "量子コンピュータの仕組みを、高校生にも分かるように、800字くらいで説明してください。"
# A computer that needs longer than this for an answer is too slow for the model.
_LONGEST_WAIT = 60.0
_NEW_SENTENCE = "今日もよく働きましたので、早めに休みましょう。"
_CALL = "ジャービス、おはよう"


async def bench(config: Config, *, soak: float) -> bool:
    report = Report()
    report.title("パソコン")
    report.add("構成", system.summary())
    found = system.gpu()
    report.add("GPU", f"{found.name} / VRAM {found.total} MiB / ドライバ {found.driver}" if found else "なし")
    async with AsyncExitStack() as at_end:
        http = await at_end.enter_async_context(client(config.ollama_url))
        server = services.ollama(http, config)
        at_end.callback(server.close)
        if not await server.ensure():
            print("Ollama が動いていないので測れません。`jarvis doctor` で確認してください。")
            return False
        models = team.models(http, config)
        quick, expert = models.quick, models.expert
        try:
            await _measure_quick(report, config, quick, expert)
            await _measure_expert(report, expert)
            await _measure_together(report, config, quick, expert)
            await _measure_cloud(report, at_end, config, models)
            await _measure_conversation(report, at_end, config, quick, expert, soak)
        except (ModelError, VoiceError) as error:
            report.add("途中で止まりました", str(error))
            return False
        finally:
            for model in (quick, expert):
                await model.unload()
            print(f"\n結果を保存しました: {report.save()}")
    return True


async def _measure_quick(report: Report, config: Config, quick: OllamaModel, expert: OllamaModel) -> None:
    report.title(f"Quick AI（CPU・RAM 常駐）: {quick.name}")
    await unload(expert)
    await unload(quick)
    before = {p.pid for p in _runners()}
    report.add("RAM への読み込み", f"{await timed(quick.load()):.1f} 秒")
    runners = [p for p in _runners() if p.pid not in before]
    # The first answer reads the instructions; every later one finds them in the cache.
    ai = QuickAI(quick, config.quick.timeout)
    await first_and_whole(ai.stream("こんにちは"))
    first, whole = [], []
    with _cpu(runners) as busy:
        for text in _SMALL_TALK:
            a, b = await first_and_whole(ai.stream(text))
            first.append(a)
            whole.append(b)
    report.times("最初の文字まで", first)
    report.times("短い返事の完成まで", whole)
    await asyncio.sleep(2)
    with _cpu(runners) as idle:
        await asyncio.sleep(5)
    report.add("使用メモリ（RAM）", f"{system.memory_of(runners):,} MiB")
    report.add("CPU 使用率", f"返事を作る間 {busy():.0f}% / 待機中 {idle():.1f}%（全スレッドで 100%）")


async def _measure_expert(report: Report, expert: OllamaModel) -> None:
    report.title(f"本格処理用のモデル（GPU）: {expert.name}")
    before = system.gpu()
    async with Peak() as peak:
        report.add("GPU への読み込み", f"{await timed(expert.load()):.1f} 秒")
        resident = await expert.resident()
        if before and resident and resident.size:
            report.add("GPU に載っている割合", f"{resident.on_gpu:.0%}")
        first, _ = await first_and_whole(
            expert.stream([{"role": "user", "content": _LONG_QUESTION}], max_tokens=200)
        )
    report.add("最初の文字まで", f"{first * 1000:,.0f} ms")
    if expert.stats:
        report.add("生成の速さ", f"{expert.stats.tokens_per_second:.1f} トークン/秒")
    if before and peak.highest:
        report.add(
            "VRAM の最大使用量", f"{peak.highest:,} / {before.total:,} MiB（読み込み前 {before.used:,} MiB）"
        )


async def _measure_together(report: Report, config: Config, quick: OllamaModel, expert: OllamaModel) -> None:
    report.title("本格処理を進めながらの Quick AI")
    await quick.load()
    ai = QuickAI(quick, config.quick.timeout)
    await first_and_whole(ai.stream("こんにちは"))
    work = expert.stream([{"role": "user", "content": _LONG_QUESTION}], max_tokens=1500)
    async with aclosing(work):
        await anext(work)
        going_on = asyncio.create_task(_drain(work))
        first, whole = [], []
        end = time.monotonic() + 15
        for text in _SMALL_TALK:
            if going_on.done() or time.monotonic() > end:
                break
            a, b = await first_and_whole(ai.stream(text))
            first.append(a)
            whole.append(b)
        going_on.cancel()
        await asyncio.gather(going_on, return_exceptions=True)
    report.times("最初の文字まで", first)
    report.times("短い返事の完成まで", whole)


async def _measure_cloud(
    report: Report, at_end: AsyncExitStack[Any], config: Config, models: team.Models
) -> None:
    """How fast the AI services answer, and whether the expert here goes on undisturbed meanwhile."""
    pool = team.pool(config, models, await team.connect(at_end, config))
    if not pool.services:
        return
    report.title("クラウドの AI（送ったのは、この測定用の質問だけです）")
    await pool.look_around()
    for provider in pool.services:
        asked = [e for e in pool.line_up(Route("", Job.TALK, (provider.id,)), "local") if e.id == provider.id]
        await _measure_expert_outside(report, provider.name, asked, _QUESTIONS[2], Job.TALK)
    searchers = [e for e in pool.line_up(Route("", Job.SEARCH), "local") if e.search]
    await _measure_expert_outside(report, "Web 検索", searchers, _LOOK_UP, Job.SEARCH)
    alone = models.expert.stats
    if not searchers or not alone:
        return
    work = models.expert.stream([{"role": "user", "content": _LONG_QUESTION}], max_tokens=200)
    await asyncio.gather(
        _drain(work), _measure_expert_outside(report, "並行した Web 検索", searchers, _LOOK_UP, Job.SEARCH)
    )
    if together := models.expert.stats:
        report.add(
            "手元のモデルの速さ",
            f"単独 {alone.tokens_per_second:.1f} → 並行 {together.tokens_per_second:.1f} トークン/秒",
        )


async def _measure_expert_outside(
    report: Report, what: str, experts: list[Expert], question: str, job: Job
) -> None:
    for expert in experts:
        try:
            answer = expert.answer(Assignment(Turn(0, question), job), lambda: None)
            first, whole = await first_and_whole(answer)
        except ModelError as error:
            report.add(what, f"失敗（{plainly(error)}）")
            continue
        model = expert.model.name if isinstance(expert, CloudExpert) else expert.name
        report.add(what, f"最初の文字まで {first:.1f} 秒 / 全部で {whole:.1f} 秒（{model}）")
        return


async def _measure_conversation(
    report: Report,
    at_end: AsyncExitStack[Any],
    config: Config,
    quick: OllamaModel,
    expert: OllamaModel,
    soak: float,
) -> None:
    """Speaks to JARVIS with a made-up voice and listens for the answer, with no real sound."""
    report.title("音声での会話（話し終わってから声が返るまで）")
    http = await at_end.enter_async_context(client(config.voice.url))
    engine = services.voicevox(http, config)
    at_end.callback(engine.close)
    if downloads.missing_speech_models(config.folders.speech) or not await engine.ensure():
        report.add("結果", "音声認識のモデルか VOICEVOX がないので測れませんでした")
        return
    voice = Voicevox(http, config.voice, settings.home() / "data" / "voice")
    await voice.prepare()
    await voice.preload(instant.fixed_phrases())
    report.add("新しい一文の音声合成", f"{await timed(voice.synthesize(_NEW_SENTENCE)) * 1000:,.0f} ms")
    async with _Room(config, voice, quick, expert) as room:
        await room.ask(_FIXED[0])
        for what, texts in (("定型の返事", _FIXED), ("Quick AI の返事", _SMALL_TALK[:4])):
            report.times(what, [w for text in texts if (w := (await room.ask(text)).get("first reply"))])
        waits = [await room.ask(text, until="answer") for text in _QUESTIONS]
        report.times("本格処理の受付の返事", [w["first reply"] for w in waits if "first reply" in w])
        report.times("本格処理の答え", [w["answer"] for w in waits if "answer" in w])
        await _measure_standby(report, room, await voice.synthesize(_LONG_QUESTION))
        if soak:
            await _soak(report, room, soak)


async def _measure_standby(report: Report, room: "_Room", talk: Samples) -> None:
    report.title("待機中（呼ばれるのを待っている間）")
    own = [psutil.Process()]
    room.mode = Mode.STANDBY
    with _cpu(own) as silent:
        await asyncio.sleep(10)
    room.speak(talk)
    with _cpu(own) as busy:
        await asyncio.sleep(min(10, len(talk) / SPEAKER_RATE))
    report.add(
        "CPU 使用率", f"静かなとき {silent():.1f}% / 話し声がするとき {busy():.1f}%（全スレッドで 100%）"
    )
    waits = [(await room.ask(_CALL, mode=Mode.STANDBY)).get("first reply") for _ in range(3)]
    report.times(f"「{_CALL}」と呼んでから返事まで", [w for w in waits if w])
    answers = [await room.clap_twice() for _ in range(3)]
    report.times("手を 2 回たたいてから返事まで", [w for w in answers if w])


async def _soak(report: Report, room: "_Room", minutes: float) -> None:
    report.title(f"続けて動かしたときのメモリ（{minutes:g} 分、始め → 半分 → 終わり）")
    turns = 0
    # Caches fill up at first. What still grows in the second half goes on growing.
    seen = [_memory()]
    for _ in range(2):
        end = time.monotonic() + minutes * 30
        while time.monotonic() < end:
            text = (*_FIXED, *_SMALL_TALK, *_QUESTIONS)[turns % 14]
            await room.ask(text, until="answer" if text in _QUESTIONS else "first reply")
            turns += 1
        seen.append(_memory())
    for what in seen[0]:
        start, middle, last = (memory[what] for memory in seen)
        report.add(what, f"{start:,} → {middle:,} → {last:,} MiB（後半 {last - middle:+,} MiB）")
    report.add("会話の回数", f"{turns} 回")


def _memory() -> dict[str, int]:
    return {
        "JARVIS": system.memory_of([psutil.Process()]),
        "Ollama": system.memory_of([*system.processes("ollama"), *_runners()]),
        "VOICEVOX": system.memory_of(system.processes("run")),
    }


class _Room:
    """JARVIS with a microphone that hears made-up speech and a loudspeaker that makes no sound."""

    def __init__(self, config: Config, voice: Voicevox, quick: OllamaModel, expert: OllamaModel) -> None:
        from .voice.claps import ClapDetector
        from .voice.stt import ReazonSpeech
        from .voice.vad import Endpointer, SileroVad

        self._loudspeaker = _MuteLoudspeaker()
        self._speaker = Speaker(voice, self._loudspeaker, lambda error: None)
        self._core = Core(
            quick=QuickAI(quick, config.quick.timeout),
            # Nothing leaves the computer here: this is about how fast the computer is.
            pool=Pool(
                LocalExpert(expert, max_tokens=150, timeout=config.expert.timeout), team.usage(config), {}
            ),
            mouth=self._speaker,
            bus=EventBus(),
            progress_after=config.expert.progress_after,
        )
        self._listener = Listener(
            Endpointer(
                SileroVad(config.folders.speech / downloads.VAD.name, config.mic.sensitivity),
                end_silence=config.mic.end_silence,
            ),
            ReazonSpeech(config.folders.speech, config.mic.threads),
            self._speaker,
            echo=lambda near, far: (near, near),
            claps=ClapDetector(config.mic.clap_level),
            on_heard=self._heard,
            on_claps=self._core.attend,
            on_mode=lambda mode: None,
            busy=lambda: False,
            idle_after=0,
        )
        self._voice = voice
        self._speech: list[Samples] = []
        self._waited: dict[str, float] = {}
        self._jobs: list[asyncio.Task[None]] = []

    @property
    def mode(self) -> Mode:
        return self._listener.mode

    @mode.setter
    def mode(self, now: Mode) -> None:
        self._listener.mode = now

    async def __aenter__(self) -> "_Room":
        self._jobs = [
            asyncio.create_task(self._speaker.run()),
            asyncio.create_task(self._listener.run(self._microphone)),
        ]
        return self

    async def __aexit__(self, *what: object) -> None:
        await self._core.stop()
        for job in self._jobs:
            job.cancel()
        await asyncio.gather(*self._jobs, return_exceptions=True)

    async def ask(self, text: str, until: str = "first reply", mode: Mode = Mode.OPEN) -> dict[str, float]:
        """Says something to JARVIS; gives the seconds until each reply began."""
        sound = await self._voice.synthesize(text)
        await self._silence()
        self.mode = mode
        self._waited = {}
        self.speak(sound)
        limit = time.monotonic() + (_LONGEST_WAIT if mode is Mode.OPEN else 10)
        while until not in self._waited and time.monotonic() < limit:
            await asyncio.sleep(0.02)
        # The rest of the answer would only take time.
        await self._core.stop()
        return self._waited

    async def clap_twice(self) -> float | None:
        """The seconds from the second clap until JARVIS says something."""
        await self._silence()
        self.mode = Mode.STANDBY
        self._loudspeaker.began = 0.0
        first, second = clap(0.5), clap(0.4, seed=2)
        self._speech = _blocks(np.concatenate([first, np.zeros(MIC_RATE // 8, np.float32), second]))
        while self._speech:
            await asyncio.sleep(0.005)
        clapped = time.perf_counter() - len(second) / MIC_RATE
        while not self._loudspeaker.began and time.perf_counter() < clapped + 5:
            await asyncio.sleep(0.005)
        await self._core.stop()
        return self._loudspeaker.began - clapped if self._loudspeaker.began else None

    def speak(self, sound: Samples) -> None:
        """This is what the microphone hears next."""
        self._speech = _blocks(resample(sound, SPEAKER_RATE, MIC_RATE))

    async def _silence(self) -> None:
        while self._speech or self._speaker.audible:
            await asyncio.sleep(0.05)

    async def _heard(self, text: str, stopped: float) -> None:
        await self._core.handle(text, by_voice=True, heard=stopped)
        if self._core.conversation.latest:
            self._waited = self._core.conversation.latest.waited

    async def _microphone(self) -> AsyncGenerator[tuple[Samples, Samples]]:
        noise = np.random.default_rng(0)
        due = time.perf_counter()
        while True:
            due += MIC_BLOCK / MIC_RATE
            await asyncio.sleep(max(0, due - time.perf_counter()))
            silence = noise.normal(0, 0.0005, MIC_BLOCK).astype(np.float32)
            yield (self._speech.pop(0) + silence if self._speech else silence), silence


class _MuteLoudspeaker:
    def __init__(self) -> None:
        # When it last had something to play.
        self.began = 0.0
        self._stopped = asyncio.Event()

    async def play(self, samples: Samples) -> None:
        self.began = time.perf_counter()
        self._stopped.clear()
        try:
            async with asyncio.timeout(len(samples) / SPEAKER_RATE):
                await self._stopped.wait()
        except TimeoutError:
            pass

    def stop(self) -> None:
        self._stopped.set()

    def turn(self, volume: float) -> None:
        pass


def _blocks(sound: Samples) -> list[Samples]:
    return [sound[at : at + MIC_BLOCK] for at in range(0, len(sound) - MIC_BLOCK, MIC_BLOCK)]


def _runners() -> list[psutil.Process]:
    """The processes in which Ollama keeps its models."""
    return system.processes("llama-server", "ollama_llama_server")


@contextmanager
def _cpu(group: list[psutil.Process]) -> Iterator[Callable[[], float]]:
    """Gives the share of the whole CPU that these processes used inside the block."""

    def used() -> float:
        return sum(sum(p.cpu_times()[:2]) for p in group if p.is_running())

    share = 0.0
    began, before = time.perf_counter(), used()
    yield lambda: share
    share = (used() - before) / (time.perf_counter() - began) / (psutil.cpu_count() or 1) * 100


async def _drain(pieces: AsyncGenerator[str]) -> None:
    async for _ in pieces:
        pass
