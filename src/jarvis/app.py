"""Puts JARVIS together: starts what it needs, keeps it going, and takes it down at the end."""

import asyncio
import logging
import math
import time
from collections.abc import AsyncGenerator, Callable, Coroutine
from contextlib import AsyncExitStack, aclosing, suppress
from typing import Any, Protocol

import httpx
import numpy as np

from . import config as settings
from . import downloads, services, system, team
from .config import Config, VoiceConfig
from .console import Console
from .core import instant
from .core.cloud import PROVIDERS
from .core.core import Consent, Core
from .core.events import EventBus, Experts, MicrophoneTurned, Preferred, Problem, Talking
from .core.expert import HERE
from .core.model import ModelError, ModelMissing
from .core.ollama import OllamaModel, client
from .core.pool import Pool
from .core.quick import QuickAI
from .services import Server
from .voice.listener import Listener, Mode
from .voice.reference import Reference
from .voice.sound import Samples, loudness
from .voice.speaker import Silence, Speaker
from .voice.tts import VoiceError, Voicevox

log = logging.getLogger(__name__)

_HEARTBEAT = 60.0
# A voice that fails fails for every sentence; the user is told once in this many seconds.
_COMPLAINT_PAUSE = 60.0

_RUN_SETUP = "「準備と点検」（setup.bat）で入れてください。"
_WHO = {HERE: "手元のモデル", "cloud": "クラウドの AI"}
_SAMPLE = "こんにちは。ジャービスです。ご用件をどうぞ。"
_NOTHING = np.zeros(0, np.float32)


class Screen(Protocol):
    """Where the conversation is shown and typed: the window, or a terminal."""

    # What there is to type besides what is said to JARVIS.
    help: str

    @property
    def interactive(self) -> bool:
        """Whether somebody is typing; False if the input is a file."""

    def note(self, text: str, *, passing: bool = False) -> None:
        """What the user asked to see. A passing note only tells what is going on."""

    def lines(self) -> AsyncGenerator[str]:
        """Each line the user types, until they want to leave."""


class App:
    def __init__(
        self,
        config: Config,
        *,
        voice: bool,
        standby: bool = False,
        screen: Callable[[EventBus], Screen] = Console,
    ) -> None:
        self._config = config
        self._with_voice = voice
        self._begins = Mode.STANDBY if standby else Mode.OPEN
        self._bus = EventBus()
        self._screen = screen(self._bus)
        self._jobs: set[asyncio.Task[None]] = set()
        self._replies: set[asyncio.Task[None]] = set()
        self._listener: Listener | None = None
        self._own_voice = Reference()
        self._heard = _NOTHING
        self._complained = -math.inf
        self._studio: httpx.AsyncClient
        # Until everything has started
        self._mouth: Speaker | Silence = Silence()
        self._core: Core
        self._pool: Pool
        self._expert_model: OllamaModel

    async def run(self) -> None:
        self._screen.note("JARVIS を起動しています…", passing=True)
        async with AsyncExitStack() as at_end:
            try:
                await self._start(at_end)
                await self._converse()
            finally:
                self._screen.note("終了しています…", passing=True)
                for job in (*self._replies, *self._jobs):
                    job.cancel()
                await asyncio.gather(*self._replies, *self._jobs, return_exceptions=True)

    async def _start(self, at_end: AsyncExitStack[Any]) -> None:
        config = self._config
        http = await at_end.enter_async_context(client(config.ollama_url))
        server = services.ollama(http, config)
        at_end.callback(server.close)
        models = team.models(http, config)
        self._expert_model = models.expert
        at_end.push_async_callback(self._unload, models.quick)
        pool = team.pool(config, models, await team.connect(at_end, config), self._tell)
        phrases = instant.fixed_phrases(provider.spoken for provider in pool.services)
        mouth, _ = await asyncio.gather(self._open_mouth(at_end, phrases), self._wake(server, models.quick))
        core = Core(
            quick=QuickAI(models.quick, config.quick.timeout),
            pool=pool,
            mouth=mouth,
            bus=self._bus,
            progress_after=config.expert.progress_after,
            consent=Consent(config.cloud.use),
            first=config.cloud.first,
            on_sleep=self._sleep,
        )
        at_end.push_async_callback(core.stop)
        self._core, self._pool, self._mouth = core, pool, mouth
        self._tell_who_there_is()
        self._bus.publish(Preferred(core.first))
        self._spawn(server.keep_up(_HEARTBEAT), "Ollama の見守り")
        self._spawn(self._keep_loaded(core, models.quick, pool), "モデルの常駐")
        self._spawn(pool.look_around(), "クラウドの AI の確認")
        if self._with_voice:
            self._listener = await self._open_ears(core, mouth)
        waits = self._listener and self._begins is Mode.STANDBY
        core.announce(instant.READY_WHEN_CALLED if waits else instant.READY)
        if self._listener:
            self._listener.mode = self._begins
        else:
            self._bus.publish(MicrophoneTurned(None))

    async def _wake(self, server: Server, quick: OllamaModel) -> None:
        if not await server.ensure():
            why = "起動しませんでした" if server.command else "入っていません"
            self._tell(f"Ollama が{why}。{_RUN_SETUP}")
            return
        try:
            await quick.load()
        except ModelMissing:
            self._tell(f"即答用のモデル {quick.name} がありません。{_RUN_SETUP}")
        except ModelError as error:
            self._tell(f"即答用のモデルを読み込めません: {error}")

    async def _keep_loaded(self, core: Core, quick: OllamaModel, pool: Pool) -> None:
        """Keeps the models in memory for as long as JARVIS runs."""
        expert = self._expert_model
        try:
            if not await expert.installed():
                self._tell(f"本格処理用のモデル {expert.name} がありません。{_RUN_SETUP}")
        except ModelError as error:
            log.warning("nothing is known about the expert: %s", error)
        before: list[str] = []
        while True:
            now = []
            # The expert first: to make room for it, Ollama may drop the quick model. While it works
            # it stays anyway.
            if self._config.expert.keep_loaded and not core.gpu.taken:
                now.append(await _hold(self._expert_model))
            now.append(await _hold(quick))
            await self._check_room(pool)
            if now != before:
                log.info("in memory: %s", " / ".join(now))
            before = now
            await asyncio.sleep(_HEARTBEAT)

    async def _check_room(self, pool: Pool) -> None:
        """Tells the user when the model did not fit on the GPU, because that makes it slow."""
        try:
            resident = await self._expert_model.resident()
        except ModelError:
            return
        short = resident is not None and not resident.fits and bool(await _gpu())
        if short and not pool.here.crowded_out:
            self._tell(
                "GPU のメモリが足りず、モデルの一部が CPU で動いているので、答えが遅くなります。"
                "ゲームなどを閉じるか、答える AI をクラウドに切り替えてください。"
            )
        pool.here.crowded_out = short

    async def _open_mouth(self, at_end: AsyncExitStack[Any], phrases: list[str]) -> Speaker | Silence:
        if not self._with_voice:
            return Silence()
        config = self._config.voice
        http = self._studio = await at_end.enter_async_context(client(config.url))
        engine = services.voicevox(http, self._config)
        at_end.callback(engine.close)
        if not await engine.ensure():
            why = "起動しませんでした" if engine.command else "入っていません"
            self._tell(f"VOICEVOX が{why}。声は出さず、文字だけで答えます。{_RUN_SETUP}")
            return Silence()
        voice = self._voice(config)
        try:
            await voice.prepare()
            if voice.unmade(phrases):
                self._screen.note(
                    "よく使う返事の声を作っています（初回だけ、1〜2分かかります）…", passing=True
                )
            await voice.preload(phrases)
            from .voice.audio import Loudspeaker

            loudspeaker = Loudspeaker(config.device, self._own_voice)
        except (VoiceError, ImportError, OSError) as error:
            self._tell(f"声を出せないので、文字だけで答えます: {error}")
            return Silence()
        at_end.callback(loudspeaker.close)
        self._spawn(engine.keep_up(_HEARTBEAT), "VOICEVOX の見守り")
        speaker = Speaker(voice, loudspeaker, self._voice_failed, lambda now: self._bus.publish(Talking(now)))
        self._spawn(speaker.run(), "読み上げ")
        return speaker

    async def _open_ears(self, core: Core, mouth: Speaker | Silence) -> Listener | None:
        speech = self._config.folders.speech
        if downloads.missing_speech_models(speech):
            self._tell(f"音声認識のモデルがありません。文字で入力できます。{_RUN_SETUP}")
            return None
        config = self._config.mic
        try:
            from .voice.audio import Microphone
            from .voice.claps import ClapDetector
            from .voice.echo import EchoCanceller
            from .voice.stt import ReazonSpeech
            from .voice.vad import Endpointer, SileroVad

            microphone = Microphone(config.device, self._tell, self._own_voice)
            stt = await asyncio.to_thread(ReazonSpeech, speech, config.threads)
            vad = SileroVad(speech / downloads.VAD.name, config.sensitivity)
            echo = EchoCanceller(self._own_voice.move)
        except (ImportError, OSError, RuntimeError) as error:
            self._tell(f"マイクを使えないので、文字で入力してください: {error}（{_RUN_SETUP}）")
            return None

        def turned(mode: Mode) -> None:
            core.listening = mode is Mode.OPEN
            self._bus.publish(MicrophoneTurned(mode))

        async def frames() -> AsyncGenerator[tuple[Samples, Samples]]:
            try:
                async with aclosing(microphone.frames()) as blocks:
                    async for near, far in blocks:
                        self._heard = near
                        yield near, far
            finally:
                self._heard = _NOTHING

        listener = Listener(
            Endpointer(vad, end_silence=config.end_silence),
            stt,
            mouth,
            echo=echo,
            claps=ClapDetector(config.clap_level) if config.claps else None,
            on_heard=lambda text, stopped: core.handle(text, by_voice=True, heard=stopped),
            on_claps=core.attend,
            on_mode=turned,
            busy=lambda: bool(core.tasks.active) or not mouth.idle,
            idle_after=config.idle_after,
        )
        self._spawn(listener.run(frames), "音声入力")
        return listener

    async def _converse(self) -> None:
        core = self._core
        async with aclosing(self._screen.lines()) as lines:
            async for line in lines:
                match line:
                    case "":
                        if not self.quiet():
                            self._switch_microphone(Mode.STANDBY)
                    case "/mute":
                        self._switch_microphone(Mode.OFF)
                    case "/quit":
                        return
                    case "/stop":
                        await self.halt()
                    case "/usage":
                        self._screen.note(self._pool.usage.summary())
                    case _ if line == "/model" or line.startswith("/model "):
                        if self.choose(line.removeprefix("/model").strip()):
                            self._show_experts()
                    case _ if line.startswith("/"):
                        self._screen.note(self._screen.help)
                    case _:
                        reply = asyncio.create_task(core.handle(line, by_voice=False))
                        self._replies.add(reply)
                        reply.add_done_callback(self._replies.discard)
        if not self._screen.interactive:
            # The input was a file that has come to its end; the answers have not.
            while self._replies or core.tasks.active or not self._mouth.idle:
                await asyncio.sleep(0.1)

    def levels(self) -> tuple[float, float]:
        """How loud it is at the microphone and at the loudspeaker just now, in dB. Any thread may ask."""
        return loudness(self._heard), loudness(self._own_voice.latest())

    def quiet(self) -> bool:
        """Ends what JARVIS is saying; False if it says nothing."""
        return self._mouth.interrupt()

    async def halt(self) -> None:
        """Ends the talking and all work."""
        await self._core.stop()
        self._screen.note(instant.STOPPED)

    async def sample(self, config: VoiceConfig) -> None:
        """Lets the user hear how JARVIS would sound. Raises VoiceError if that is not possible."""
        if not isinstance(self._mouth, Speaker):
            raise VoiceError("いまは声を出せません。")
        voice = self._voice(config)
        await voice.prepare()
        self._mouth.interrupt()
        reply = self._mouth.open(urgent=True, voice=voice)
        reply.feed(_SAMPLE)
        reply.close()

    def _voice(self, config: VoiceConfig) -> Voicevox:
        return Voicevox(self._studio, config, settings.home() / "data" / "voice")

    def choose(self, wish: str) -> bool:
        """Changes who does the work. False if that is not possible, or not known yet."""
        if wish in (HERE, "cloud", *PROVIDERS):
            if missing := self._core.prefer(wish):
                self._tell(missing)
                return False
        elif wish:
            self._spawn(self._change_expert(wish), "モデルの切り替え")
            return False
        return True

    def _tell_who_there_is(self) -> None:
        services = tuple((p.id, p.name) for p in self._pool.services)
        self._bus.publish(Experts(self._expert_model.name, services))

    def _show_experts(self) -> None:
        core, pool = self._core, self._pool
        first = PROVIDERS[core.first].name if core.first in PROVIDERS else _WHO[core.first]
        others = ["local", *(("cloud", *(p.id for p in pool.services)) if pool.services else ())]
        self._screen.note(
            f"最初に答えるのは: {first}\n手元のモデル: {pool.here.name}\n"
            f"切り替えるには /model と名前を入力します（{', '.join(others)}、または Ollama のモデル名）"
        )

    async def _change_expert(self, name: str) -> None:
        """Puts another model on the GPU, until JARVIS ends."""
        core, before = self._core, self._expert_model
        model = team.expert_model(before.http, self._config, name)
        if name == before.name:
            self._screen.note(f"{name} をもう使っています。")
            return
        try:
            if not await model.installed():
                self._tell(f"{name} は入っていません。設定の「AI」で選んで、{_RUN_SETUP}")
                return
            if core.gpu.taken:
                self._tell("今の作業が終わってから切り替えてください。")
                return
            self._screen.note(f"{name} を読み込んでいます…", passing=True)
            self._pool.here.model = self._expert_model = model
            began = time.perf_counter()
            with suppress(ModelMissing):
                await before.unload()
            await model.load()
            core.prefer(HERE)
        except ModelError as error:
            self._pool.here.model = self._expert_model = before
            self._tell(f"{name} を読み込めません: {error}")
            return
        self._screen.note(f"{name} に切り替えました（{time.perf_counter() - began:.1f} 秒）。")
        self._tell_who_there_is()
        await self._check_room(self._pool)

    async def _unload(self, quick: OllamaModel) -> None:
        """Gives the memory back at once instead of after the keep-alive time."""
        for model in (quick, self._expert_model):
            try:
                async with asyncio.timeout(5):
                    await model.unload()
            except (ModelError, TimeoutError) as error:
                log.info("%s was not unloaded: %s", model.name, error)

    def turn_microphone(self, mode: Mode) -> None:
        if self._listener:
            self._listener.mode = mode
        elif self._screen.interactive:
            self._screen.note("マイクは使えません。文字で入力してください。")

    def _switch_microphone(self, down: Mode) -> None:
        """Down to this mode, or back to a conversation if that is where it is."""
        now = self._listener.mode if self._listener else down
        self.turn_microphone(Mode.OPEN if now in (down, Mode.OFF) else down)

    def _sleep(self) -> None:
        if self._listener:
            self._listener.mode = Mode.STANDBY

    def _spawn(self, work: Coroutine[Any, Any, None], what: str) -> None:
        """Runs something that is meant to go on until the end."""

        async def watch() -> None:
            try:
                await work
            except Exception as error:
                log.exception("%s stopped", what)
                self._tell(f"{what}が止まりました: {error}（詳しくは data/logs/jarvis.log）")

        job = asyncio.create_task(watch(), name=what)
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)

    def _voice_failed(self, error: Exception) -> None:
        log.warning("no voice: %s", error)
        if time.monotonic() - self._complained > _COMPLAINT_PAUSE:
            self._complained = time.monotonic()
            self._tell(f"声を出せません: {error}")

    def _tell(self, text: str) -> None:
        self._bus.publish(Problem(text))


async def _hold(model: OllamaModel) -> str:
    """Loads the model, or just lets it stay on; says how that went."""
    try:
        await model.load()
        return str(await model.resident())
    except ModelError as error:
        return f"not {model.name}: {error}"


async def _gpu() -> system.Gpu | None:
    return await asyncio.to_thread(system.gpu)
